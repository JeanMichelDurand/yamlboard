"""Relative dates on a date field: the ``period`` filter, on the report page and in dashboards."""

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
import yaml

from tests.conftest import db_url
from yamlboard import dashboards, export_cmd, i18n, kpi, settings, times, url_state
from yamlboard import query as q
from yamlboard.dashboards import Cell, Settings, Variable
from yamlboard.dialects import for_name
from yamlboard.engine import columns_for, dialect_of, engine_for, run
from yamlboard.schema import Grain, Report, ReportError, parse_report

APP = Path(__file__).parents[1] / "src" / "yamlboard" / "app.py"
TODAY = "2026-05-10"
ROWS = 129  # one a day at 12:00, 2026-01-02 to today
WEEK = q.Filter("day", "period", ("last_7_days",))


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setenv(times.TODAY_VAR, TODAY)


def spec(**over) -> dict:
    return {"id": "orders", "title": "Orders", "datasource": "db", "sql": "select * from orders", "result_columns": [
        {"name": "day", "type": "date", "label": "Order date", "filterable": True, "groupable": True,
         "grains": ["day", "week", "month"]},
        {"name": "at", "type": "timestamp", "label": "Paid at", "filterable": True, "groupable": True,
         "grains": ["hour", "day", "month"]},
        {"name": "region", "filterable": True, "groupable": True},
        {"name": "n", "type": "integer", "filterable": True, "measures": ["sum"]}],
        "view": {"rows": ["day"], "chart": "column"}} | over


def report(**over) -> Report:
    return Report.model_validate(spec(**over))


def without(*names, **over) -> Report:
    s = spec(**over)
    for c in s["result_columns"]:
        c["filterable"] = c["name"] not in names
    return Report.model_validate(s)


@pytest.fixture
def folder(tmp_path):
    with duckdb.connect(str(tmp_path / "o.duckdb")) as con:
        con.execute(f"""create table orders as select (timestamp '2026-01-02 12:00' + i * interval 1 day)::date as day,
            timestamp '2026-01-02 12:00' + i * interval 1 day as at, ['North', 'South'][1 + i % 2] as region, i as n
            from range({ROWS}) r(i)""")
    (tmp_path / "datasources.yml").write_text(f"db: duckdb:///{tmp_path}/o.duckdb?access_mode=read_only\n")
    (tmp_path / "orders.yml").write_text(yaml.safe_dump(spec()))
    return tmp_path


# --- the filter ----------------------------------------------------------------


def test_a_period_becomes_bounds_when_the_sql_is_written(monkeypatch):
    r, d = report(), for_name("duckdb")
    binds = q.count(r, d, {}, [WEEK]).binds
    assert list(binds.values()) == [date(2026, 5, 3), date(2026, 5, 10)]
    hour = q.count(r, d, {}, [q.Filter("at", "period", ("last_hour",))]).binds
    assert list(hour.values()) == [datetime(2026, 5, 10, 22, 59), datetime(2026, 5, 10, 23, 59)]
    monkeypatch.setenv(times.TODAY_VAR, "2026-06-01")
    assert q.count(r, d, {}, [WEEK]).binds["yb_1"] == date(2026, 6, 1)


@pytest.mark.parametrize("field, values, message", [
    ("day", ("last_hour",), "takes one of yesterday"), ("day", ("x' or 1=1",), "takes one of yesterday"),
    ("day", (), "got nothing"), ("at", ("last_day", "last_year"), "takes one of last_hour"),
    ("n", ("last_day",), "needs a date or timestamp field"), ("region", ("last_day",), "needs a date or timestamp"),
])
def test_a_wrong_period_is_refused_in_a_query_a_file_and_a_link(field, values, message):
    with pytest.raises(q.NotAllowed, match=message):
        q.count(report(), for_name("duckdb"), {}, [q.Filter(field, "period", values)])
    bad = {"field": field, "op": "period", "values": list(values)}
    with pytest.raises(ReportError, match=message):
        parse_report(yaml.safe_dump(spec(view={"filters": [bad]})))
    found, skipped = settings.checked_filters(report(), [bad])
    assert not found and message in skipped[0]


def test_a_period_is_kept_by_name_in_yaml_a_saved_view_and_a_link():
    r = parse_report(yaml.safe_dump(spec(view={"filters": [{"field": "day", "op": "period", "values": "last_7_days"}]})))
    assert settings.view_filters(r) == [WEEK]
    state = {"orders:filters": [WEEK]}
    assert settings.view_of(state, report())["filters"] == [{"field": "day", "op": "period", "values": ["last_7_days"]}]
    keys, skipped = settings.restore(settings.dumps(settings.export(state, {"orders": report()})), {"orders": report()})
    assert not skipped and keys["orders:filters"] == [WEEK]
    link = url_state.write(report(), [WEEK], {}, {}, {})
    assert "last_7_days" in link["orders:filters"] and url_state.read(report(), link).filters == [WEEK]


def test_the_grain_and_whole_periods_follow_a_period():
    r = report()
    assert q.default_grain(r, "day", {}, [q.Filter("day", "period", ("last_year",))]) is Grain.WEEK
    assert q.default_grain(r, "day", {}, [WEEK]) is Grain.DAY
    assert q.timeframe(r, "day", {}, [WEEK])[0] == datetime(2026, 5, 3)
    assert q.timeframe(r, "day", {}, [WEEK, q.Filter("day", "is_null")]) is None  # an alternative widens it
    weeks = q._naive([date(2026, 4, 27), date(2026, 5, 4)])
    assert q.complete_periods(weeks, r, "day", Grain.WEEK, {}, [WEEK]).tolist() == [False, True]


def test_a_period_and_an_empty_date_are_alternatives():
    sql = q.count(report(), for_name("duckdb"), {}, [WEEK, q.Filter("day", "is_null"), q.Filter("region", "in", ("a",))]).sql
    assert "(day IS NULL OR day BETWEEN :yb_0 AND :yb_1)" in sql


def test_a_click_in_a_period_keeps_to_the_period():
    f, month = report().field_map, q.Filter("at", "period", ("last_month",))  # 10 April 23:59 to 10 May 23:59
    click = lambda name, start, grain, *on: q.within_period(f[name], q.pick_filter(f[name], start, grain), on).values
    assert click("day", datetime(2026, 5, 1), Grain.MONTH, WEEK) == (date(2026, 5, 3), date(2026, 5, 10))
    assert click("day", datetime(2026, 5, 4), Grain.DAY, WEEK) == (date(2026, 5, 4), date(2026, 5, 4))
    assert click("day", datetime(2026, 5, 1), Grain.MONTH) == (date(2026, 5, 1), date(2026, 5, 31))
    assert click("at", datetime(2026, 4, 1), Grain.MONTH, month) == (
        datetime(2026, 4, 10, 23, 59), datetime(2026, 4, 30, 23, 59, 59, 999999))
    assert click("at", datetime(2026, 5, 1), Grain.MONTH, month) == (datetime(2026, 5, 1), datetime(2026, 5, 10, 23, 59))
    assert click("at", datetime(2026, 4, 20), Grain.DAY, month) == (date(2026, 4, 20), date(2026, 4, 20))
    assert q.within_period(f["day"], q.Filter("day", "is_null"), [WEEK]).op == "is_null"


def test_an_export_of_a_view_with_a_period(folder):
    (folder / "orders.yml").write_text(yaml.safe_dump(spec(view={"rows": ["region"], "filters": [
        {"field": "day", "op": "period", "values": ["last_7_days"]}]})))
    out = folder / "x.csv"
    assert export_cmd.export_report(str(folder), "orders", view="aggregate", fmt="csv", out=str(out)) == (0, "")
    assert out.read_text().splitlines()[1:] == ["North,4", "South,4"]  # 3 to 10 May, a row a day


# --- those of the calendar --------------------------------------------------------


def test_a_calendar_period_is_whole_and_follows_the_clock(folder, monkeypatch):
    r, d = report(), for_name("duckdb")
    bounds = lambda field, name: list(q.count(r, d, {}, [q.Filter(field, "period", (name,))]).binds.values())
    assert bounds("day", "yesterday") == [date(2026, 5, 9)] * 2
    assert bounds("day", "this_month") == [date(2026, 5, 1), date(2026, 5, 31)]
    assert bounds("day", "this_year") == [date(2026, 1, 1), date(2026, 12, 31)]
    assert bounds("at", "yesterday") == [datetime(2026, 5, 9), datetime(2026, 5, 9, 23, 59, 59, 999999)]   # not today's midnight
    engine = engine_for(f"duckdb:///{folder}/o.duckdb?access_mode=read_only")
    cmap = columns_for(engine, r, {})
    count = lambda name: [int(run(engine, q.count(r, d, {}, [q.Filter(f, "period", (name,))], columns_map=cmap)).iloc[0, 0]) for f in ("day", "at")]
    assert (count("yesterday"), count("this_month"), count("this_year")) == ([1, 1], [10, 10], [ROWS, ROWS])
    monkeypatch.setenv(times.TODAY_VAR, "2028-03-01")
    assert bounds("day", "yesterday") == [date(2028, 2, 29)] * 2


def test_a_calendar_period_is_the_boards_day(monkeypatch):
    """At 02:00 UTC on 1 March, New York is still in February; and its clock changes on 8 March."""
    zone, at = "America/New_York", datetime(2026, 3, 1, 2)
    assert times.period_bounds("this_month", True, at, zone) == (date(2026, 2, 1), date(2026, 2, 28))
    assert times.period_bounds("yesterday", False, at, zone) == (datetime(2026, 2, 27, 5), datetime(2026, 2, 28, 4, 59, 59, 999999))
    assert times.period_bounds("yesterday", False, at, zone, local=True) == (
        datetime(2026, 2, 27), datetime(2026, 2, 27, 23, 59, 59, 999999))
    lo, hi = times.period_bounds("yesterday", False, datetime(2026, 3, 9, 12), zone)
    assert hi - lo == timedelta(hours=23) - timedelta(microseconds=1)


def test_a_number_of_this_month_is_compared_with_the_same_part_of_the_last(monkeypatch):
    for name, was in (("yesterday", (date(2026, 5, 8), date(2026, 5, 8))), ("this_month", (date(2026, 4, 1), date(2026, 4, 10))),
                      ("this_year", (date(2025, 1, 1), date(2025, 5, 10)))):
        b = kpi.before(report(), {}, [q.Filter("day", "period", (name,))])
        assert b.filters == [q.Filter("day", "between", was)], name


def ranged(rules=()) -> Report:
    return report(parameters=[{"name": n, "type": "date", "required": True} for n in ("s", "e")],
                  ranges=[{"start": "s", "end": "e", "field": "day"}], rules=list(rules))


def test_the_new_periods_do_not_change_what_a_report_opens_on():
    """A longest period of 31 days opened on the last month, the last one of the list."""
    offered = lambda r: settings.periods(r, r.ranges[0])
    r = ranged([{"param": "s", "rule": "max_days", "value": 31, "other": "e"}])
    assert offered(r) == ["yesterday", "last_day", "last_7_days", "this_month", "last_month"]
    assert settings.default_period(r, r.ranges[0], offered(r)) == "last_month"
    r = ranged([{"param": "s", "rule": "max_days", "value": 400, "other": "e"}])
    assert settings.default_period(r, r.ranges[0], offered(r)) == "last_year"
    assert settings.default_period(r, r.ranges[0], ["yesterday"]) == settings.CUSTOM


def test_a_link_and_a_dashboard_keep_a_calendar_period_by_its_name():
    r = ranged()
    link = url_state.write(r, [], {"s": "this_month"}, {}, {})
    assert link["orders:period:s"] == "this_month" and url_state.read(r, link).periods == {"s": "this_month"}
    p = plan(r, period="this_month")
    assert p.period == "This month (2026-05-01 to 2026-05-31)" and p.raw_params == {"s": date(2026, 5, 1), "e": date(2026, 5, 31)}
    assert dashboards.filter_text(plan(period="yesterday").filters[0], report()) == "Order date: Yesterday (2026-05-09)"


def test_a_period_that_ends_now_is_not_named_as_one_of_the_calendar():
    """*Last month* beside *This month* reads as the calendar month before, and *Last day* beside *Yesterday* as yesterday."""
    names = {n: times.period_name(n) for n in times.PERIODS}
    assert [names[n] for n in ("last_day", "last_month", "last_year")] == ["Since yesterday", "One month to today", "Last 12 months"]
    assert times.period_bounds("last_day", True) == (date(2026, 5, 9), date(2026, 5, 10))
    with i18n.spoken("fr"):
        assert [times.period_name(n) for n in ("yesterday", "this_month", "this_year", "last_year")] == [
            "Hier", "Ce mois-ci", "Cette année", "12 derniers mois"]
        assert [times.period_name(n) for n in ("last_day", "last_month")] == ["Depuis hier", "Depuis un mois"]


# --- the report page -------------------------------------------------------------


@pytest.fixture
def page(folder, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["advanced"] = True
    return at


def test_the_report_page_offers_the_periods_then_dates(page):
    page.run()
    page.selectbox(key="orders:new_field").set_value("day").run()
    period = page.selectbox(key="orders:new:day:period")
    assert period.options == ["Yesterday", "Since yesterday", "Last 7 days", "This month", "One month to today", "Last 3 months", "This year",
                              "Last 12 months", "Custom dates"]
    assert any(c.value == "2026-05-03 to 2026-05-10, UTC" for c in page.caption)   # what the choice covers
    page.button(key="orders:add").click().run()
    assert not page.exception and page.session_state["orders:filters"] == [WEEK]
    assert any("Order date: Last 7 days" in c.value for c in page.caption)
    assert "BETWEEN" in page.code[0].value and "last_7_days" in str(page.query_params["orders:filters"])
    assert page.segmented_control(key="orders:grain:day").value == Grain.DAY
    # another period takes its place, and so do two dates
    page.selectbox(key="orders:new_field").set_value("day").run()
    page.selectbox(key="orders:new:day:period").set_value("last_month").run()
    page.button(key="orders:add").click().run()
    assert page.session_state["orders:filters"] == [q.Filter("day", "period", ("last_month",))]
    page.selectbox(key="orders:new_field").set_value("day").run()
    page.selectbox(key="orders:new:day:period").set_value("custom").run()
    page.date_input(key="orders:new:day:lo").set_value(date(2026, 3, 1)).run()
    page.button(key="orders:add").click().run()
    assert page.session_state["orders:filters"] == [q.Filter("day", "between", (date(2026, 3, 1), None))]
    page.selectbox(key="orders:new_field").set_value("at").run()
    assert page.selectbox(key="orders:new:at:period").options[0] == "Last hour"
    assert not page.exception and not page.error


def test_a_filter_is_changed_in_its_place(page):
    """It could only be removed and added again."""
    page.run()
    page.session_state["orders:filters"] = [
        q.Filter("region", "in", ("North",)), WEEK, q.Filter("n", "between", (1, None)), q.Filter("region", "not_contains", ("x",)),
        q.Filter("day", "not_null")]
    page.run()
    state = page.session_state

    def edit(i: int, *steps, apply=True):
        page.button(key=f"orders:change:{i}").click().run()
        key = f"orders:changed:{state['orders:filter_changing'][0]}:"
        for kind, name, value in steps:
            getattr(page, kind)(key=key + name).set_value(value).run()
        if apply:
            page.button(key="orders:apply").click().run()
        assert not page.exception and not page.error
        return key

    key = edit(0, apply=False)
    assert page.multiselect(key=key + "values").value == ["North"]                  # opens on its values
    assert page.button(key="orders:change:0").label == "Close"
    page.multiselect(key=key + "values").set_value(["South"]).run()
    assert state["orders:filters"][0].values == ("North",)                          # not before Apply
    page.button(key="orders:apply").click().run()
    assert state["orders:filters"][0] == q.Filter("region", "in", ("South",))
    page.multiselect(key=key + "values").set_value([]).run()                        # still open
    page.button(key="orders:apply").click().run()
    assert state["orders:filters"][0].values == ("South",) and any("Choose a value first" in c.value for c in page.caption)
    page.button(key="orders:change:0").click().run()
    assert not [b for b in page.button if b.key == "orders:apply"]

    edit(1, ("selectbox", "period", "this_month"))
    edit(2, ("number_input", "hi", 50))
    key = edit(3, apply=False)
    assert (page.segmented_control(key=key + "not").value, page.text_input(key=key + "text").value) == ("Exclude", "x")
    page.text_input(key=key + "text").set_value("y").run()
    page.button(key="orders:apply").click().run()
    assert state["orders:filters"] == [
        q.Filter("region", "in", ("South",)), q.Filter("day", "period", ("this_month",)), q.Filter("n", "between", (1, 50)),
        q.Filter("region", "not_contains", ("y",)), q.Filter("day", "not_null")]
    assert "this_month" in str(page.query_params["orders:filters"])


def test_a_changed_date_keeps_its_place_and_the_others_rules(page):
    hours = q.Filter("at", "between", (datetime(2026, 5, 1, 10), datetime(2026, 5, 1, 10, 59, 59, 999999)))
    page.run()
    page.session_state["orders:filters"] = [
        hours, q.Filter("day", "between", (date(2026, 5, 1), date(2026, 5, 2))), q.Filter("day", "between", (date(2026, 4, 1), None)),
        q.Filter("day", "in", (date(2026, 5, 4),)), q.Filter("region", "is_null")]
    page.run()
    keys = {b.key for b in page.button}
    assert "orders:change:2" in keys and "orders:change:3" not in keys              # no box for a list of days
    page.button(key="orders:change:0").click().run()
    page.button(key="orders:apply").click().run()
    assert page.session_state["orders:filters"][0] == hours                        # nothing changed: its hours stay
    page.button(key="orders:change:2").click().run()
    n = page.session_state["orders:filter_changing"][0]
    page.selectbox(key=f"orders:changed:{n}:period").set_value("yesterday").run()
    page.button(key="orders:apply").click().run()
    assert not page.exception
    assert page.session_state["orders:filters"] == [hours, q.Filter("day", "period", ("yesterday",)), q.Filter("region", "is_null")]
    assert page.button(key="orders:change:1").label == "Close"                     # it follows its filter


@pytest.mark.parametrize("bounds", [(1, 9007199254740993), (1.5, 3), (-(2**53), None), (float("inf"), None), ("1", "3"),
                                    (date(1, 1, 1), date(9999, 12, 31))])
def test_a_bound_that_no_box_holds_has_no_edit(page, bounds):
    """The box of whole numbers stops at 2**53 - 1, with an error on every run until a reload, and showed 1.5 as 1."""
    page.run()
    page.session_state["orders:filters"] = [q.Filter("day" if isinstance(bounds[0], date) else "n", "between", bounds)]
    page.run()
    assert not [b for b in page.button if b.key == "orders:change:0"] and [b for b in page.button if (b.key or "").startswith("orders:rm:0")]


def test_a_bound_that_is_not_touched_stays_as_it_was(page):
    ten = datetime(2026, 5, 1, 10)
    page.run()
    page.session_state["orders:filters"] = [
        q.Filter("at", "between", (datetime(2026, 4, 1, 8), ten)), q.Filter("day", "between", (date(2010, 1, 1), date(2010, 12, 31))),
        q.Filter("n", "between", (2**53 - 1, None))]
    page.run()

    def edit(i, box, value):
        page.button(key=f"orders:change:{i}").click().run()
        key = f"orders:changed:{page.session_state['orders:filter_changing'][0]}:{box}"
        (page.date_input if i < 2 else page.number_input)(key=key).set_value(value).run()
        page.button(key="orders:apply").click().run()
        assert not page.exception
        return page.session_state["orders:filters"][i].values

    assert edit(0, "lo", date(2026, 4, 3)) == (datetime(2026, 4, 3), ten)
    page.button(key="orders:change:0").click().run()                              # closed, then the other end
    assert edit(0, "hi", date(2026, 5, 2)) == (datetime(2026, 4, 3), datetime(2026, 5, 2, 23, 59, 59, 999999))
    assert edit(1, "hi", date(2026, 4, 3)) == (date(2010, 1, 1), date(2026, 4, 3))   # more than ten years on
    assert edit(2, "lo", 5) == (5, None)


def test_the_sidebar_says_which_dates_a_calendar_period_covers(folder, page, monkeypatch):
    (folder / "orders.yml").write_text(yaml.safe_dump(spec(
        parameters=[{"name": n, "type": "date", "required": True} for n in ("s", "e")], ranges=[{"start": "s", "end": "e", "field": "day"}])))
    monkeypatch.delenv(times.TODAY_VAR)
    monkeypatch.setattr(times, "now", lambda zone=None: datetime(2026, 5, 10, 9, 30))
    page.run()
    for name, said in (("yesterday", "2026-05-09, UTC"), ("this_year", "2026-01-01 to 2026-12-31, UTC"), ("last_day", "2026-05-09 to today, UTC")):
        page.selectbox(key="orders:period:s").set_value(name).run()
        assert not page.exception and said in [c.value for c in page.sidebar.caption]


def test_leaving_a_period_out_takes_two_dates(page):
    page.run()
    page.selectbox(key="orders:new_field").set_value("day").run()
    page.segmented_control(key="orders:new:day:not").set_value("Exclude").run()
    assert not page.exception and not [s for s in page.selectbox if s.key == "orders:new:day:period"]
    assert page.date_input(key="orders:new:day:lo")


# --- dashboards --------------------------------------------------------------------


def plan(r=None, *, view=None, variables=(), **over) -> dashboards.Plan:
    r = r or report()
    return dashboards.plan(Cell(r.id, view=view or {}), r, Settings(**over), variables)


def test_a_dashboards_period_filters_a_report_without_a_range():
    p = plan(period="last_7_days")
    assert p.filters == [WEEK] == p.keys["orders:filters"] and not p.unapplied
    assert dashboards.filter_text(p.filters[0], report()) == f"Order date: Last 7 days (2026-05-03 to {TODAY})"
    assert dashboards.with_grains(p, report(), {}).grains == {"day": Grain.DAY}
    days = (date(2026, 2, 1), date(2026, 2, 3))
    assert plan(period="custom", dates=days).filters == [q.Filter("day", "between", days)]
    assert plan(period="custom").filters == [] == plan().filters  # dates being picked, and none


def test_the_date_a_period_filters():
    grouped_at = report(view={"rows": ["at"]})
    assert plan(grouped_at, period="last_hour").filters == [q.Filter("at", "period", ("last_hour",))]
    split = report(view={"rows": ["region"], "columns": ["at"]})
    assert plan(split, period="last_day").filters[0].field == "at"
    only = without("at", view={"rows": ["region"]})
    assert plan(only, period="last_7_days").filters == [WEEK]
    assert plan(without("day"), period="last_7_days").filters[0].field == "at"  # grouped on one it cannot filter


@pytest.mark.parametrize("r, period, message", [
    (report(view={"rows": ["region"]}), "last_day", "several dates (Order date, Paid at) and the chart is grouped by none"),
    (without("day", "at"), "last_day", "no date that can be filtered"),
    (report(), "last_hour", "Order date has no time of day"),
])
def test_a_period_that_cannot_apply_says_why(r, period, message):
    p = plan(r, period=period)
    assert not p.filters and len(p.unapplied) == 1 and message in p.unapplied[0]


def test_a_period_replaces_what_the_view_keeps_of_the_date_and_not_what_it_leaves_out():
    view = {"filters": [{"field": "day", "op": "between", "values": ["2026-01-01", "2026-01-31"]},
                        {"field": "day", "op": "is_null", "values": []},
                        {"field": "day", "op": "not_in", "values": ["2026-05-05"]},
                        {"field": "region", "op": "in", "values": ["North"]}]}
    assert plan(view=view, period="last_7_days").filters == [
        q.Filter("day", "not_in", (date(2026, 5, 5),)), q.Filter("region", "in", ("North",)), WEEK]


def test_a_dashboard_filter_on_the_date_wins_over_the_period():
    days = (date(2026, 2, 1), date(2026, 2, 3))
    p = plan(period="last_7_days", variables=[Variable("day", days)])
    assert p.filters == [q.Filter("day", "between", days)] and not p.unapplied and p.period_filter is None
    assert plan(period="last_7_days", variables=[Variable("day", ())]).filters == [WEEK]  # empty: not filtered


def test_a_report_with_a_range_is_as_before():
    r = report(parameters=[{"name": "s", "type": "date", "required": True}, {"name": "e", "type": "date", "required": True}],
               ranges=[{"start": "s", "end": "e", "field": "day"}])
    p = plan(r, period="last_month")
    assert not p.filters and p.period == "One month to today (2026-04-10 to 2026-05-10)" and p.raw_params["s"] == date(2026, 4, 10)


def test_the_dashboard_page_filters_and_says_it(folder, page, monkeypatch):
    from yamlboard import board

    ran, real = [], board.run
    monkeypatch.setattr(board, "run", lambda e, s: ran.append(real(e, s)) or ran[-1])
    (folder / "dashboards").mkdir()
    (folder / "dashboards" / "d.json").write_text(json.dumps({
        "yamlboard_dashboard": 1, "name": "D", "variables": [{"field": "n", "values": []}],
        "cells": [{"report": "orders"}, {"report": "orders", "view": {"row": "region"}}]}))
    page.run()
    page.switch_page("board_pages/dashboard.py").run()
    assert not page.exception and not page.error
    assert max(df["count"].sum() for df in ran if "count" in df) == ROWS
    prefix = next(s.key for s in page.selectbox if s.label == "Period").removesuffix("period")
    ran.clear()
    page.selectbox(key=prefix + "period").set_value("last_7_days").run()
    assert not page.exception and not page.error
    captions = [c.value for c in page.caption]
    assert sum("Order date: Last 7 days" in c for c in captions) == 1
    assert 8 in [df["count"].sum() for df in ran if "count" in df]
    # the first chart's own settings win
    page.session_state["dashboard:D:c0:tune"] = True
    page.run()
    page.selectbox(key=prefix + "c0:period").set_value("last_day").run()
    assert not page.exception and any("Order date: Since yesterday" in c.value for c in page.caption)


# --- Oracle ---------------------------------------------------------------------------


@pytest.mark.db("oracle")
def test_every_kind_of_oracle_date_takes_a_period(monkeypatch):
    """Rows on the first and last day of a week, one a second too early; a DATE has a time of day."""
    monkeypatch.delenv(times.TODAY_VAR)
    sql = """select id, cast(t as date) as day, cast(t as date) as day_time, cast(t as timestamp) as ts,
        from_tz(t, 'UTC') at time zone '+09:00' as tz, cast(from_tz(t, 'UTC') as timestamp with local time zone) as ltz
        from (select 1 as id, cast(sys_extract_utc(systimestamp) - interval '1' minute as timestamp) as t from dual union all
        select 2, cast(sys_extract_utc(systimestamp) - interval '6' day as timestamp) from dual union all
        select 3, cast(sys_extract_utc(systimestamp) - interval '40' day as timestamp) from dual union all
        select 4, cast(null as timestamp) from dual)"""
    r = Report.model_validate({"id": "o", "title": "O", "datasource": "db", "sql": sql, "fields": [
        {"name": "id", "type": "integer"}, {"name": "day", "type": "date", "filterable": True, "groupable": True,
                                             "grains": ["day", "month"]},
        *({"name": n, "type": "timestamp", "filterable": True, "groupable": True, "grains": ["day", "month"]}
          for n in ("day_time", "ts", "tz", "ltz"))]})
    engine = engine_for(db_url("oracle"))
    d, cmap = dialect_of(engine), columns_for(engine, r, {})

    def ids(*filters) -> list[int]:
        return sorted(run(engine, q.detail(r, d, {}, filters, order=[("id", False)], columns_map=cmap))["id"].tolist())

    for name in ("day", "day_time", "ts", "tz", "ltz"):
        assert ids(q.Filter(name, "period", ("last_7_days",))) == [1, 2], name
        assert ids(q.Filter(name, "period", ("last_year",))) == [1, 2, 3], name
        assert ids(q.Filter(name, "period", ("last_7_days",)), q.Filter(name, "is_null")) == [1, 2, 4], name
        p = dashboards.plan(Cell("o", view={"row": name}), r, Settings(period="last_7_days"))
        df = run(engine, q.aggregate(r, d, {}, p.filters, rows=[q.Group(name, Grain.DAY)], columns_map=cmap))
        assert df["count"].sum() == 2, name
        if name != "day":
            assert ids(q.Filter(name, "period", ("last_hour",))) == [1], name
    today = run(engine, q.detail(r, d, {}, [], order=[("id", False)], columns_map=cmap))["day"].iloc[0]
    assert ids(q.Filter("day", "between", (today.date(), today.date()))) == [1]  # its whole day, not its midnight
