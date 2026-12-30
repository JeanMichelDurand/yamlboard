"""KPI cards: the period before, the numbers and their change, on the board and on a dashboard."""

import json
from datetime import date, datetime
from pathlib import Path

import duckdb
import pandas as pd
import pytest
import yaml
from streamlit.testing.v1 import AppTest

import yamlboard
from yamlboard import dashboards, kpi, settings, times
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.engine import Workspace, dialect_of, engine_for, run
from yamlboard.schema import Aggregation, AxisDef, Report, Units

APP = Path(yamlboard.__file__).with_name("app.py")
AT = datetime(2026, 5, 15, 10, 30)
DAYS = [{"name": "a", "type": "date"}, {"name": "b", "type": "date"}]
TIMES = [{"name": "a", "type": "timestamp"}, {"name": "b", "type": "timestamp"}]


def report(parameters=(), ranges=(), **more):
    return Report.model_validate({
        "id": "r", "title": "R", "datasource": "db", "sql": "select * from t", "parameters": list(parameters),
        "ranges": list(ranges), "fields": [
            {"name": "ts", "type": "timestamp", "filterable": True, "groupable_rows": True, "grains": ["day"]},
            {"name": "day", "type": "date", "filterable": True},
            {"name": "region", "filterable": True, "groupable": True},
            {"name": "ms", "type": "number", "measures": ["avg", "sum", "count_distinct"]}], **more})


def d(text):
    return date.fromisoformat(text)


def t(text):
    return datetime.fromisoformat(text)


# --- the period before --------------------------------------------------------


@pytest.mark.parametrize(("now", "was"), [
    (("2026-03-01", "2026-03-31"), "2026-02-01 to 2026-02-28"),  # a month: the month before
    (("2026-01-01", "2026-03-31"), "2025-10-01 to 2025-12-31"),  # a quarter
    (("2024-01-01", "2024-12-31"), "2023-01-01 to 2023-12-31"),  # a year, of 366 days
    (("2026-03-02", "2026-03-08"), "2026-02-23 to 2026-03-01"),  # a week
    (("2026-03-10", "2026-03-10"), "2026-03-09"),
    (("2026-03-05", "2026-03-14"), "2026-02-23 to 2026-03-04"),  # as many days
    (("2026-05-01", "2026-05-31"), "2026-04-01 to 2026-04-15"),  # not over: the same part of April
    (("2026-05-08", "2026-05-15"), "2026-04-30 to 2026-05-07"),
])
def test_days(now, was):
    """A range of dates on a date field: whole days."""
    r = report(DAYS, [{"start": "a", "end": "b", "field": "day"}])
    b = kpi.before(r, {"a": d(now[0]), "b": d(now[1])}, [], AT)
    assert kpi.span_text(b.was) == was and b.filters == []
    assert kpi.span_text((datetime.combine(b.params["a"], t("2026-01-01").time()),
                          kpi._day_end(b.params["b"]))) == was


def test_today_is_compared_with_the_same_hours():
    r = report(DAYS, [{"start": "a", "end": "b", "field": "ts"}])
    b = kpi.before(r, {"a": d("2026-05-14"), "b": d("2026-05-15")}, [], AT)
    assert (b.params["a"], b.params["b"]) == (d("2026-05-12"), d("2026-05-13"))
    assert b.filters == [q.Filter("ts", "between", (t("2026-05-12"), t("2026-05-13T10:30")))]
    b = kpi.before(report(TIMES, [{"start": "a", "end": "b"}], sql="select * from t where ts between :a and :b"), {"a": t("2026-05-15T00:00"), "b": t("2026-05-15T23:59")},
                   [], AT)
    assert (b.params["a"], b.params["b"], b.filters) == (t("2026-05-14"), t("2026-05-14T10:30"), [])


def test_instants():
    r = report(TIMES, [{"start": "a", "end": "b", "field": "ts"}])
    b = kpi.before(r, {"a": t("2026-05-14T10:30"), "b": t("2026-05-15T10:30")}, [], AT)
    assert b.params == {"a": t("2026-05-13T10:30"), "b": t("2026-05-14T10:29:59.999999")}  # no instant in both


def test_a_period_filter_without_a_range(monkeypatch):
    monkeypatch.setattr(times, "now", lambda zone=None: AT)
    region = q.Filter("region", "in", ("North",))
    b = kpi.before(report(), {}, [region, q.Filter("ts", "period", ("last_day",))])
    assert b.filters == [region, q.Filter("ts", "between", (t("2026-05-13T10:30"), t("2026-05-14T10:29:59.999999")))]
    b = kpi.before(report(), {}, [q.Filter("day", "period", ("last_7_days",))])  # today and the 7 days before
    assert b.filters == [q.Filter("day", "between", (d("2026-04-30"), d("2026-05-07")))]


def test_a_filter_narrows_the_range():
    r = report(DAYS, [{"start": "a", "end": "b", "field": "ts"}])
    b = kpi.before(r, {"a": d("2026-03-01"), "b": d("2026-03-31")}, [q.Filter("ts", "between", (d("2026-03-10"), d("2026-03-11")))],
                   AT)
    assert b.params == {"a": d("2026-03-08"), "b": d("2026-03-09")}
    assert b.filters == [q.Filter("ts", "between", (d("2026-03-08"), d("2026-03-09")))]


@pytest.mark.parametrize(("params", "filters"), [
    ({}, []),
    ({}, [q.Filter("ts", "between", (d("2026-03-01"), None))]),
    ({}, [q.Filter("ts", "not_between", (d("2026-03-01"), d("2026-03-02")))]),
    ({}, [q.Filter("ts", "period", ("last_day",)), q.Filter("day", "period", ("last_day",))]),
    ({}, [q.Filter("ts", "period", ("last_day",)), q.Filter("ts", "is_null")]),
    ({"a": d("2026-03-01"), "b": None}, []),
])
def test_no_period_or_several(params, filters):
    r = report(DAYS, [{"start": "a", "end": "b", "field": "ts"}]) if params else report()
    assert kpi.before(r, params, filters, AT) is None


def test_several_dates_are_not_compared():
    """Only one of them would move: March's orders closed last week, against February's closed last week."""
    r = report(DAYS, [{"start": "a", "end": "b", "field": "ts"}])
    march = {"a": d("2026-03-01"), "b": d("2026-03-31")}
    assert kpi.before(r, march, [q.Filter("day", "period", ("last_7_days",))], AT) is None
    four = [*DAYS, {"name": "c", "type": "date"}, {"name": "e", "type": "date"}]
    r = report(four, [{"start": "a", "end": "b", "field": "ts"}, {"start": "c", "end": "e", "field": "day"}])
    assert kpi.before(r, {**march, "c": d("2026-03-01"), "e": d("2026-03-31")}, [], AT) is None
    assert kpi.before(r, {**march, "c": None, "e": None}, [], AT) is not None  # the other one is not used


# --- the numbers --------------------------------------------------------------


@pytest.mark.parametrize(("now", "was", "axis", "said"), [
    (110, 100, {}, "+10 (+10.0%)"), (90, 100, {}, "-10 (-10.0%)"), (5, 0, {}, "+5"), (0, 0, {}, "0"),
    (7, 7, {}, "0 (0%)"), (-5, -10, {}, "+5 (+50.0%)"),
    (0.5, 0.4, {"units": "percent"}, "+10.00 pts (+25.0%)"),
    (12_500, 10_000, {"units": "thousands", "prefix": "$"}, "+$2.50 k (+25.0%)"),
])
def test_change(now, was, axis, said):
    assert kpi.change(now, was, AxisDef.model_validate(axis)) == said


def test_number():
    assert [kpi.number(v, AxisDef()) for v in (1234, 1234.5, 0.00123, -3.0)] == ["1,234", "1,234.50", "0.00123", "-3"]
    assert kpi.number(0.1234, AxisDef(units=Units.PERCENT, decimals=1)) == "12.3%"
    assert kpi.number(-1500, AxisDef(units=Units.THOUSANDS, prefix="$")) == "-$1.50 k"


# --- on a database ------------------------------------------------------------

YAML = {
    "id": "r", "title": "Waits", "datasource": "db", "sql": "select * from t",
    "parameters": [{"name": "a", "type": "date", "required": True}, {"name": "b", "type": "date", "required": True}],
    "ranges": [{"start": "a", "end": "b", "field": "ts"}],
    "fields": [
        {"name": "ts", "type": "timestamp", "filterable": True, "groupable_rows": True, "grains": ["day"]},
        {"name": "region", "filterable": True, "groupable": True},
        {"name": "ms", "type": "number", "measures": ["avg", "sum"]}],
    "view": {"chart": "kpi", "measures": [{"field": "ms", "aggregation": "avg", "good": "down"}, {"field": "*"}],
             "rows": ["ts"]},
}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """February: 1 row of 10 on the 1st, 3 rows of 20 on the 2nd (an average of 17.5, of the daily averages 15);
    March: 2 rows of 35."""
    path = str(tmp_path / "w.duckdb")
    with duckdb.connect(path) as con:
        con.execute("create table t(ts timestamp, region text, ms double)")
        con.execute("insert into t values ('2026-02-01 08:00', 'North', 10), ('2026-02-02 08:00', 'North', 20), "
                    "('2026-02-02 09:00', 'North', 20), ('2026-02-02 10:00', 'South', 20), "
                    "('2026-03-05 08:00', 'North', 35), ('2026-03-06 08:00', 'East', 35)")
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"db": f"duckdb:///{path}"}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-03-31")
    return tmp_path


def write(folder, **changes):
    (folder / "r.yml").write_text(yaml.safe_dump({**YAML, **changes}))
    return Workspace.open(folder)


MARCH = {"a": d("2026-03-01"), "b": d("2026-03-31")}


def compared(ws, params=MARCH, filters=(), run_=None):
    r = ws.reports["r"]
    engine = engine_for(ws.url(r))
    return kpi.compare(r, dialect_of(engine), ws.url(r), params, filters, q.view_measures(r), None,
                       run_ or (lambda at, s: run(engine, s)), (ValueError,))


def test_the_average_is_of_the_rows_not_of_the_days(folder):
    was = compared(write(folder))
    assert was.values == {"avg_ms": 17.5, "count": 4}
    assert was.note == "2026-03-01 to 2026-03-31, compared with 2026-02-01 to 2026-02-28"


def test_no_row_before(folder):
    was = compared(write(folder), filters=[q.Filter("region", "in", ("East",))])
    assert was.values == {"avg_ms": None, "count": 0}


def test_a_rule_that_refuses_the_period_before(folder):
    ws = write(folder, rules=[{"param": "a", "rule": "min", "value": "2026-03-01"}])
    was = compared(ws)
    assert was.values is None and "does not go back to 2026-02-01 to 2026-02-28" in was.note


def test_a_second_query_that_fails_leaves_the_first_number(folder):
    def fail(at, s):
        error = ValueError("secret detail")
        error.run_id = "abc"
        raise error

    was = compared(write(folder), run_=fail)
    assert was.values is None and "could not be read (run `abc`" in was.note and "secret" not in was.note


def test_no_comparison_asked(folder):
    ws = write(folder, view={**YAML["view"], "kpi": {"compare": "none"}})
    assert compared(ws, run_=lambda *a: pytest.fail("ran")) == kpi.Compared()


def test_the_readers_rows_only(folder):
    ws = write(folder, sql="select * from t where region in (:reader_regions)")
    was = compared(ws, {**MARCH, **q.reader_params({"regions": ["South"]})})
    assert was.values == {"avg_ms": 20, "count": 1}


def test_it_is_an_aggregate_with_no_group_everywhere_else(folder, tmp_path):
    ws = write(folder)
    plan = q.default_plan(ws.reports["r"], MARCH)
    assert plan.rows == plan.columns == []
    out = tmp_path / "r.csv"
    assert main(["export", "r", "--reports", str(folder), "--format", "csv", "-o", str(out), "-p", "a=2026-03-01",
                 "-p", "b=2026-03-31"]) in (0, None)
    assert pd.read_csv(out).to_numpy().tolist() == [[35, 2]]  # the period shown, on one row


def test_an_alert_on_a_report_that_opens_on_cards(folder, monkeypatch, capsys):
    write(folder, parameters=[], ranges=[], alerts=[{
        "name": "Slow", "measure": {"field": "ms", "aggregation": "avg"}, "period": "yesterday", "date": "ts",
        "when": {"above": 30}, "notify": ["team"]}])
    (folder / "channels.yml").write_text(yaml.safe_dump({
        "url": "https://board.example.com/", "channels": {"team": {"type": "webhook", "url": "https://hook.example.com/x"}}}))
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-03-06")
    monkeypatch.chdir(folder)
    assert main(["alert", str(folder), "--dry-run"]) in (0, None)
    assert "ok     r / Slow: 1 of 1 on" in capsys.readouterr().out


def board(folder, **state):
    at = AppTest.from_file(str(APP), default_timeout=60)
    for k, v in state.items():
        at.session_state[k] = v
    return at.run()


def dates(params=MARCH):
    return {"r:period:a": settings.CUSTOM, "r:range:a": (params["a"], params["b"])}


def test_the_board(folder):
    write(folder)
    at = board(folder, **dates())
    assert not at.exception and not at.error
    average, count = at.metric
    assert (average.label, average.value, average.delta) == ("Average of ms", "35", "+17.50 (+100.0%)")
    assert (count.value, count.delta) == ("2", "-2 (-50.0%)")
    assert average.proto.color != count.proto.color  # good: down, and none
    said = [c.value for c in at.caption]
    assert "Before: 17.50" in said and any("compared with 2026-02-01 to 2026-02-28" in c for c in said)
    assert not [s for s in at.selectbox if s.label in ("Group rows by", "Split columns by")]


def test_a_dashboard(folder):
    write(folder)
    (folder / "dashboards").mkdir()
    doc = {"yamlboard_dashboard": 1, "name": "D", "grid": {"columns": 1, "height": 200},
           "settings": {"period": "custom", "start": "2026-03-01", "end": "2026-03-31"},
           "cells": [{"report": "r"}, {"report": "r", "view": {"chart": "column", "row": "ts"}, "settings": {"chart": "kpi"}}]}
    (folder / "dashboards" / "d.json").write_text(json.dumps(doc))
    found, errors = dashboards.load_dir(folder / "dashboards")
    assert found and not errors
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception and not at.error
    assert [m.value for m in at.metric] == ["35", "2", "35", "2"]
    assert at.metric[0].delta == "+17.50 (+100.0%)"


def test_the_view_as_yaml_keeps_what_the_cards_need(folder):
    ws = write(folder, view={**YAML["view"], "kpi": {"compare": "none"}})
    out = settings.view_of({}, ws.reports["r"])
    assert out["chart"] == "kpi" and out["kpi"] == {"compare": "none"} and out["measures"][0]["good"] == "down"
    assert Aggregation.AVG.value == out["measures"][0]["aggregation"]
