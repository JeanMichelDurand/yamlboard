"""What a person picks is what they get: each chart type of the menu, with each kind of measure, is the chart drawn, or the page
says why in its place. A rule once drew another chart in silence, and its tests held it to that."""

import json
import re
from pathlib import Path

import duckdb
import pandas as pd
import pytest
import streamlit as st
import yaml
from streamlit.testing.v1 import AppTest

from yamlboard import charts
from yamlboard import query as q
from yamlboard.schema import Aggregation, ChartType, Report

APP = Path(__file__).parent.parent / "src" / "yamlboard" / "app.py"
AGGS = ["sum", "avg", "min", "max", "median", "count_distinct", "p90"]
REPORT = {
    "id": "r", "title": "R", "datasource": "db", "sql": "select * from t",
    "fields": [{"name": "cat", "filterable": True, "groupable": True}, {"name": "team", "filterable": True, "groupable": True},
               {"name": "n", "type": "number", "measures": AGGS}, {"name": "m", "type": "number", "measures": ["sum", "avg"]}]}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = str(tmp_path / "w.duckdb")
    with duckdb.connect(path) as con:
        con.execute("create table t as select 'c' || i % 3 as cat, 't' || i % 4 as team, i::double as n, i * 2.0 as m from range(1, 40) r(i)")
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"db": f"duckdb:///{path}"}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    monkeypatch.setenv("YAMLBOARD_CHARTS", "vega")
    return tmp_path


def write(folder, split, measures, chart="line"):
    view = {"rows": ["cat"], "columns": ["team"] if split else [], "chart": chart, "measures": measures}
    (folder / "r.yml").write_text(yaml.safe_dump({**REPORT, "view": view}))
    st.cache_resource.clear()


def drawn(at):
    return [json.loads(c.proto.spec) for c in at.get("arrow_vega_lite_chart") or at.get("vega_lite_chart")]


def units(spec):
    return [u for part in spec["layer"] for u in units(part)] if "layer" in spec else [spec]


def is_it(kind, spec, split):
    """Whether ``spec`` has the shape a person expects of ``kind``: read from the marks, not from yamlboard's own rules."""
    first = next(u for u in units(spec) if "mark" in u)
    mark = first["mark"]["type"] if isinstance(first["mark"], dict) else first["mark"]
    enc = {**spec.get("encoding", {}), **first.get("encoding", {})}
    if kind.one_dimension:
        return mark == "arc" and bool(first["mark"].get("innerRadius")) is (kind is ChartType.DONUT)
    if kind in (ChartType.LINE, ChartType.AREA):
        return mark == kind.value and (kind is ChartType.LINE or not split or enc["y"]["stack"] in (True, "zero"))
    value = "x" if kind in charts.BARS else "y"
    offset = "yOffset" if kind in charts.BARS else "xOffset"
    stack = enc[value].get("stack")
    return mark == "bar" and enc[value]["type"] == "quantitative" and (
        stack == "normalize" if kind in charts.PERCENT else
        not split or (stack in (True, "zero") and offset not in enc if kind.stacked else offset in enc))


@pytest.mark.parametrize("split", [True, False])
@pytest.mark.parametrize("name", AGGS)
def test_each_chart_type_of_the_menu(folder, name, split):
    write(folder, split, [{"field": "n", "aggregation": name}])
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    for kind in ChartType:
        at.selectbox(key="r:chart").set_value(kind).run()
        assert not at.exception
        if kind.cards:
            assert at.metric, kind
        elif specs := drawn(at):
            assert is_it(kind, specs[0], split), (kind, specs[0])
            if kind in (ChartType.COLUMN_STACKED, ChartType.BAR_STACKED) and not split:  # as plain columns: the page says why
                assert any("Nothing to stack yet" in c.value for c in at.caption), kind
        else:  # refused, and told in the chart's place
            assert name == "p90" and any("cannot be added up" in x.value for x in (*at.info, *at.warning, *at.error)), kind


@pytest.mark.parametrize("split", [True, False])
@pytest.mark.parametrize("names", [("sum", "sum"), ("avg", "avg"), ("sum", "avg")])
def test_each_chart_type_with_two_measures(folder, names, split):
    write(folder, split, [{"field": f, "aggregation": a} for f, a in zip("nm", names, strict=True)])
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    seen = {}
    for kind in ChartType:
        at.selectbox(key="r:chart").set_value(kind).run()
        assert not at.exception and (drawn(at) or kind.cards and at.metric), kind
        shape = re.sub(r"[0-9a-f]{32}|(param|view)_\d+", "", json.dumps(drawn(at)))
        assert shape not in seen, f"{kind} and {seen.get(shape)} draw the same chart"
        seen[shape] = kind


@pytest.mark.parametrize("name", ["sum", "avg", "count_distinct", "median"])
def test_each_chart_type_on_a_dashboard(folder, name):
    write(folder, True, [{"field": "n", "aggregation": name}])
    (folder / "dashboards").mkdir()
    kinds = [k for k in ChartType if not k.cards]
    (folder / "dashboards" / "d.json").write_text(json.dumps(
        {"yamlboard_dashboard": 1, "name": "D", "cells": [{"report": "r", "view": {"chart": k.value}} for k in kinds]}))
    at = AppTest.from_file(str(APP), default_timeout=60).run().switch_page("board_pages/dashboard.py").run()
    assert not at.exception
    specs = drawn(at)
    assert len(specs) == len(kinds)
    assert [k for k, spec in zip(kinds, specs, strict=True) if not is_it(k, spec, True)] == []


@pytest.mark.parametrize("kind", [ChartType.COLUMN_STACKED, ChartType.BAR_PERCENT, ChartType.AREA])
@pytest.mark.parametrize("engine", ["charts", "charts_plotly"])
def test_the_grey_values_of_a_stack_are_together_at_its_end(engine, kind):
    build = pytest.importorskip(f"yamlboard.{engine}").build
    r = Report.model_validate(REPORT)
    m = q.Measure("n", Aggregation.SUM)
    names = [f"t{i:02}" for i in range(12)]  # the odd ones are the largest, so named
    df = pd.DataFrame([(c, t, 100 + i if i % 2 else 1 + i) for c in "ab" for i, t in enumerate(names)], columns=["cat", "team", m.alias])
    named = list(charts.largest(df, kind, r, "cat", [m], "team"))
    assert len(named) == 8 and sorted(named) != names[:8]
    made = build(df, kind, r, "cat", m, "team")
    if engine == "charts_plotly":
        order = [t.name for t in made.data]
    else:
        spec = made.to_dict()
        place = next(t["calculate"] for t in spec["transform"] if t.get("as") == charts.PLACE)
        order = json.loads(re.match(r"indexof\((\[.*?\]),", place)[1])
        assert spec["encoding"]["order"]["field"] == charts.PLACE
    assert sorted(order) == names and {*order[:8]} == {*named}
