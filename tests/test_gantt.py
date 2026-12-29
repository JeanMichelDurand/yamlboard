"""The Gantt view: its section, its SQL, the bars it reads from the rows, and both engines' charts."""

import json
from datetime import date, datetime
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from yamlboard import dashboards, gantt, settings
from yamlboard import query as q
from yamlboard.dashboards import Cell
from yamlboard.dialects import DIALECTS
from yamlboard.schema import ReportError, parse_report

APP = Path(__file__).parents[1] / "src" / "yamlboard" / "app.py"
DUCK = DIALECTS["duckdb"]
NOW = datetime(2026, 3, 10, 9, 0)
YAML = """
id: g
title: G
sql: |
  select * from (values
    ('Build',  'done',  date '2026-03-02', date '2026-03-06', date '2026-03-02', date '2026-03-04'),
    ('Test',   'doing', date '2026-03-09', null,              date '2026-03-05', date '2026-03-11'),
    ('Ship',   'todo',  null,              null,              date '2026-03-12', date '2026-03-12'),
    ('Wrong',  'done',  date '2026-03-08', date '2026-03-01', null,              null),
    ('Nothing','todo',  null,              null,              null,              null)
  ) t(task, status, s, e, ps, pe)
result_columns:
  - {name: task, label: Task, filterable: true}
  - {name: status, label: Status, filterable: true, groupable: true, colors: {done: "#111111"}}
  - {name: s, type: date}
  - {name: e, type: date}
  - {name: ps, type: date}
  - {name: pe, type: date}
"""
PLAN = "gantt: {start: s, end: e, label: task, color: status, planned_start: ps, planned_end: pe}"
REPORT = parse_report(YAML + PLAN)


def rows(report=REPORT, filters=()):
    stmt = q.gantt_rows(report, DUCK, {}, filters)
    sql = stmt.sql
    for k, v in stmt.binds.items():
        sql = sql.replace(f":{k}", f"'{v}'")
    return duckdb.sql(sql).df()


def ts(text):
    return pd.Timestamp(text, tz="UTC")


@pytest.mark.parametrize("section, problem", [
    ("gantt: {start: s, end: e}", "label"),
    ("gantt: {start: task, end: e, label: task}", "gantt.start: 'task' is not a date or timestamp field"),
    ("gantt: {start: s, end: nowhere, label: task}", "gantt.end: 'nowhere' is not a date or timestamp field"),
    ("gantt: {start: s, end: e, label: nowhere}", "gantt.label: 'nowhere' is not a field"),
    ("gantt: {start: s, end: e, label: ''}", "gantt.label: '' is not a field"),
    ("gantt: {start: s, end: e, label: task, planned_start: ps}", "planned_start and planned_end go together"),
])
def test_a_gantt_names_dates_and_a_label(section, problem):
    with pytest.raises(ReportError, match=problem):
        parse_report(YAML + section)


def test_a_report_without_gantt_has_no_gantt_sql():
    with pytest.raises(q.NotAllowed, match="has no gantt"):
        q.gantt_rows(parse_report(YAML), DUCK, {})


def test_the_rows_keep_the_filters_the_first_to_start_first():
    assert rows()["yb_label"].tolist() == ["Build", "Wrong", "Test", "Ship", "Nothing"]
    assert rows(filters=[q.Filter("status", "in", ("done",))])["yb_label"].tolist() == ["Build", "Wrong"]


@pytest.mark.parametrize("name", sorted(DIALECTS))
def test_every_dialect_limits_and_orders_the_rows(name):
    sql = q.gantt_rows(REPORT, DIALECTS[name], {}).sql
    assert "ORDER BY" in sql and str(q.MAX_BARS + 1) in sql


def test_a_column_named_twice_is_ordered_once():
    same = parse_report(YAML + "gantt: {start: s, end: e, label: task, planned_start: s, planned_end: pe}")
    assert q.gantt_rows(same, DUCK, {}).sql.split("ORDER BY ")[1].splitlines()[0] == "s, task"


def test_a_date_ends_at_the_end_of_its_day_and_a_row_with_no_end_stops_now():
    b = gantt.bars(rows(), REPORT, NOW)
    build, test, ship = (b.rows[b.rows["line"] == n].iloc[0] for n in ("Build", "Test", "Ship"))
    assert (build["start"], build["end"]) == (ts("2026-03-02"), ts("2026-03-07"))
    assert (build["from"], build["to"], build["lasts"]) == ("2026-03-02", "2026-03-06", "5 days")
    assert build["planned"] == "2026-03-02 to 2026-03-04" and build["planned_end"] == ts("2026-03-05")
    assert test["end"] == ts("2026-03-10 09:00") and test["to"] == "no end yet" and test["lasts"] == "2 days"
    assert pd.isna(ship["start"]) and ship["from"] == "–" and ship["planned"] == "2026-03-12 to 2026-03-12"
    assert (b.refused, b.ongoing) == (2, 1)      # Wrong ends before it starts, Nothing has no date
    assert b.lines == ["Build", "Test", "Ship"] and b.shows_now
    said = gantt.caption(b, REPORT)
    assert "2 not drawn" in said and "1 with no end yet" in said and "2026-03-10 09:00 UTC" in said


def _bars(records, kind="timestamp", now=NOW):
    report = parse_report(YAML.replace("name: s, type: date", f"name: s, type: {kind}")
                          .replace("name: e, type: date", f"name: e, type: {kind}") + "gantt: {start: s, end: e, label: task}")
    return report, gantt.bars(pd.DataFrame(records, columns=["yb_label", "yb_start", "yb_end"]), report, now)


def test_times_are_exact_and_said_in_hours():
    _, b = _bars([("a", ts("2026-03-01 08:00"), ts("2026-03-01 10:30")), ("b", ts("2026-03-01"), ts("2026-03-02 04:00")),
                  ("c", ts("2026-03-03"), ts("2026-03-03"))])
    assert b.rows["lasts"].tolist() == ["2 h 30 min", "1 d 4 h", "0 min"]
    assert b.rows["end"].iloc[0] == ts("2026-03-01 10:30") and not b.shows_now    # all in the past


@pytest.mark.parametrize("forever", [date(9999, 12, 31), "9999-12-31", None])
def test_the_year_9999_is_no_end(forever):
    _, b = _bars([("a", date(2026, 3, 1), forever)], "date")
    assert b.ongoing == 1 and b.rows["end"].iloc[0] == ts("2026-03-10 09:00")


def test_dates_read_as_text_or_with_a_time():             # SQLite's text, Oracle's DATE
    for value in ("2026-03-01", datetime(2026, 3, 1, 15, 30)):
        _, b = _bars([("a", value, value)], "date")
        assert (b.rows["start"].iloc[0], b.rows["end"].iloc[0]) == (ts("2026-03-01"), ts("2026-03-02"))


def test_a_start_to_come_with_no_end_is_a_mark():
    _, b = _bars([("a", date(2026, 4, 1), None)], "date")
    assert b.rows["start"].iloc[0] == b.rows["end"].iloc[0] and b.rows["lasts"].iloc[0] == "–"


def test_rows_with_one_label_share_a_line_and_an_empty_one_has_its_own():
    _, b = _bars([("Ana", date(2026, 3, 5), date(2026, 3, 6)), ("Bob", date(2026, 3, 1), date(2026, 3, 2)),
                  ("Ana", date(2026, 3, 2), date(2026, 3, 3)), (None, date(2026, 3, 9), date(2026, 3, 9))], "date")
    assert b.lines == ["Bob", "Ana", "(empty)"] and gantt.height(b, REPORT) > gantt.height(b, parse_report(YAML + "gantt: {start: s, end: e, label: task}"))


def test_no_row_is_no_bar():
    b = gantt.bars(rows().head(0), REPORT, NOW)
    assert len(b.rows) == 0 and b.lines == [] and not b.shows_now


def test_vega_draws_the_plan_behind_the_bars_and_now_over_them():
    b = gantt.bars(rows(), REPORT, NOW)
    spec = gantt.build(b, REPORT).to_dict()
    assert [layer["mark"]["type"] for layer in spec["layer"]] == ["bar", "bar", "rule"]
    plan, real, _ = spec["layer"]
    assert plan["mark"]["color"] == gantt.PLANNED and plan["mark"]["size"] > real["mark"]["size"]
    assert real["encoding"]["x"]["scale"]["type"] == "utc" and real["encoding"]["y"]["sort"] == b.lines
    assert real["encoding"]["color"]["scale"]["range"][1] == "#111111"           # doing, done, todo
    assert spec["height"] == 3 * gantt.LINE + gantt.AXIS + 20 + gantt.LEGEND_ROW     # one row of legend
    assert real["encoding"]["color"]["legend"]["values"] == ["doing", "done"]     # todo is on no bar
    mine = gantt.build(b, REPORT, {"done": "#222222"}).to_dict()["layer"][1]
    assert mine["encoding"]["color"]["scale"]["range"][1] == "#222222"            # the reader's


def test_plotly_draws_the_same_bars():
    pytest.importorskip("plotly.graph_objects")
    from yamlboard import charts_plotly

    df = rows().replace({"yb_label": {"Build": "<b>Build</b>"}})
    b = gantt.bars(df, REPORT, NOW)
    fig = charts_plotly.gantt(b, REPORT)
    plan, *real = fig.data
    assert plan.marker.color == gantt.PLANNED and list(plan.y) == ["&lt;b&gt;Build&lt;/b&gt;", "Test", "Ship"]
    assert {t.name: t.marker.color for t in real}["done"] == "#111111" and len(real) == 2     # todo is only planned
    done = next(t for t in real if t.name == "done")
    assert list(done.base) == ["2026-03-02T00:00:00"] and list(done.x) == [5 * 86_400_000]
    assert fig.layout.yaxis.categoryarray[0] == "&lt;b&gt;Build&lt;/b&gt;" and len(fig.layout.shapes) == 1
    report, mark = _bars([("a", date(2026, 4, 1), None)], "date")
    assert [t.type for t in charts_plotly.gantt(mark, report).data] == ["scatter"]


def test_a_dashboard_cell_and_a_saved_view_take_the_gantt():
    def mode(view, report=REPORT):
        return dashboards.plan(Cell("g", view=view), report)

    assert mode(None).mode == "Gantt" and dashboards.chart_title(mode(None), REPORT) == "Schedule by Task"
    assert mode({"views": {"basic": ["Gantt"]}}).mode == "Gantt"
    assert mode({"views": {"basic": ["Chart", "Gantt"]}}).mode == "Chart"
    assert mode({"views": {"basic": ["Gantt"]}}, parse_report(YAML)).mode == "Chart"     # no section, no Gantt
    doc = settings.export({"g:mode:basic": ["Gantt"]}, {"g": REPORT})
    assert settings.restore(settings.dumps(doc), {"g": REPORT})[0]["g:mode:basic"] == ["Gantt"]


@pytest.fixture(params=["vega", "plotly"])
def board(request, tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    if request.param == "plotly":
        pytest.importorskip("plotly.graph_objects")
    (tmp_path / "g.yml").write_text(YAML + PLAN, encoding="utf-8")
    (tmp_path / "dashboards").mkdir()
    (tmp_path / "dashboards" / "d.json").write_text(json.dumps(
        {"yamlboard_dashboard": 1, "name": "Plan", "cells": [{"report": "g"}]}), encoding="utf-8")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    monkeypatch.setenv("YAMLBOARD_CHARTS", request.param)
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-03-10")
    return AppTest.from_file(str(APP), default_timeout=60), request.param


def _drawn(at, engine):
    return at.get("plotly_chart") if engine == "plotly" else at.get("arrow_vega_lite_chart") or at.get("vega_lite_chart")


def test_the_report_opens_on_its_gantt(board):
    at, engine = board
    at.run()
    assert not at.exception and not at.error
    assert at.segmented_control(key="g:mode:basic").options == ["Chart", "Gantt", "Detail"]
    assert "**Schedule by Task**" in [m.value for m in at.main.markdown] and len(_drawn(at, engine)) == 1
    assert any("2 not drawn" in c.value for c in at.caption)


def test_a_dashboard_draws_it(board):
    at, engine = board
    at.run()
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception and not at.error
    assert len(_drawn(at, engine)) == 1 and any("Schedule by Task" in c.value for c in at.caption)
