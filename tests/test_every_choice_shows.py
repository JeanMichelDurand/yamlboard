"""What a person picks is what they get: each chart type of the menu, with each kind of measure, is the chart drawn, or the page
says why in its place. A rule once drew another chart in silence, and its tests held it to that."""

import itertools
import json
import os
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
from yamlboard.schema import SERIES_CHARTS, Aggregation, AxisDef, AxisSide, ChartFormat, ChartType, Report, Series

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


@pytest.mark.parametrize("more", [{}, {"split_first": True}])
def test_the_title_of_an_axis_of_two_measures_leaves_the_chart_its_height(folder, more):
    """Upright, a long one was higher than the chart: Vega then gave the marks a height of zero."""
    write(folder, True, [{"field": f, "aggregation": "sum"} for f in "nm"])
    doc = yaml.safe_load((folder / "r.yml").read_text())
    doc["view"].update(more)
    (folder / "r.yml").write_text(yaml.safe_dump(doc))
    (folder / "dashboards").mkdir()
    (folder / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "grid": {"height": 400}, "cells": [{"report": "r"}]}))
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert [s["config"]["axisY"]["titleLimit"] for s in drawn(at)] == [150]
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception and all(0 < s["config"]["axisY"]["titleLimit"] <= 200 for s in drawn(at)) and drawn(at)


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


SUM, AVG = q.Measure("n", Aggregation.SUM), q.Measure("m", Aggregation.AVG)
LOG = ChartFormat(axes={AxisSide.PRIMARY: AxisDef(log=True)})
PILED = (ChartType.COLUMN_STACKED, ChartType.BAR_STACKED, ChartType.AREA)


def result(*numbers, teams=("t1", "t2")):
    """Two categories by ``teams``: ``numbers`` in turn."""
    return pd.DataFrame([(c, t, float(numbers[(i + j) % len(numbers)]), 2.0) for i, c in enumerate("ab") for j, t in enumerate(teams)],
                        columns=["cat", "team", SUM.alias, AVG.alias])


PLAIN = ChartFormat()


def what_is_said(kind, df, fmt=PLAIN, color="team", measures=(SUM,)):
    return charts.instead(df, kind, Report.model_validate(REPORT), "cat", list(measures), color, fmt)


@pytest.mark.parametrize("color", ["team", None])
@pytest.mark.parametrize("kind", [k for k in ChartType if not k.cards])
def test_a_log_scale_is_drawn_or_said_to_be_left_out(kind, color):
    same, fmt, note = what_is_said(kind, result(5, 90), LOG, color)
    assert same is kind and fmt.axis(AxisSide.PRIMARY).log is (kind not in PILED)
    assert ("log scale" in (note or "")) is (kind in PILED)


def test_a_log_scale_is_left_out_of_the_axis_that_the_chart_draws():
    """A second axis alone is drawn as the first one; a line beside 100% columns shares their axis."""
    alone = ChartFormat(axes=LOG.axes, series={SUM.alias: Series(None, AxisSide.SECONDARY), AVG.alias: Series(None, AxisSide.SECONDARY)})
    for color, measures in itertools.product(("team", None), ((SUM,), (SUM, AVG))):
        _, fmt, note = what_is_said(ChartType.COLUMN_STACKED, result(5, 90), alone, color, measures)
        assert not fmt.axis(AxisSide.PRIMARY).log and "log scale" in note
    beside = ChartFormat(axes=LOG.axes, series={AVG.alias: Series(ChartType.LINE)})
    assert "log scale" in what_is_said(ChartType.COLUMN_PERCENT, result(5, 90), beside, None, (SUM, AVG))[2]


def test_a_log_scale_stays_on_the_axis_that_has_no_stack():
    both = ChartFormat(axes={s: AxisDef(log=True) for s in AxisSide}, series={AVG.alias: Series(ChartType.LINE, AxisSide.SECONDARY)})
    for color in ("team", None):
        _, fmt, note = what_is_said(ChartType.COLUMN_STACKED, result(5, 90), both, color, (SUM, AVG))
        assert (fmt.axis(AxisSide.PRIMARY).log, fmt.axis(AxisSide.SECONDARY).log) == (False, True) and "log scale" in note
    own = ChartFormat(axes=LOG.axes, series={AVG.alias: Series(ChartType.AREA)})
    assert "log scale" in what_is_said(ChartType.COLUMN, result(5, 90), own, None, (SUM, AVG))[2]


@pytest.mark.parametrize("kind", [k for k in ChartType if not k.cards])
def test_a_share_of_a_negative_number_is_said_to_mean_nothing(kind):
    note = what_is_said(kind, result(-10, 20))[2]
    assert ("below zero" in (note or "")) is (kind.one_dimension or kind in charts.PERCENT)


def test_a_split_of_one_value_is_said(folder):
    write(folder, True, [{"field": "n", "aggregation": "sum"}])
    path = folder / "r.yml"
    path.write_text(path.read_text().replace("select * from t", "select * from t where team = 't1'"))
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    for kind in (ChartType.COLUMN, ChartType.COLUMN_STACKED, ChartType.BAR_PERCENT):
        at.selectbox(key="r:chart").set_value(kind).run()
        assert any("has one value here" in c.value for c in at.caption) is kind.stacked


MIXED = (ChartType.COLUMN_STACKED, ChartType.BAR_STACKED, ChartType.COLUMN_PERCENT, ChartType.AREA, ChartType.LINE)
# The marks on the page that somebody can see: none of no size, as those of a chart whose scale cannot place them.
SEEN = """() => [...document.querySelectorAll('.mark-rect path, .mark-area path, .mark-line path, .mark-arc path, .point path, .js-fill, ' +
  '.js-line, .slice path')].filter(p => !p.closest('.legend')).map(p => p.getBoundingClientRect()).filter(b => b.width > 3 && b.height > 3).length"""


@pytest.mark.browser
@pytest.mark.parametrize("engine", ["vega", "plotly"])
def test_each_chart_has_marks_that_a_person_sees(engine):
    """A specification can look right and draw an empty frame: this one looks at the picture."""
    sync = pytest.importorskip("playwright.sync_api")
    build = pytest.importorskip("yamlboard.charts_plotly" if engine == "plotly" else "yamlboard.charts").build
    r = Report.model_validate(REPORT)
    frames = {"two values": result(5, 90, 40), "one value": result(5, 90, teams=("t1",)), "below zero": result(-10, 20, 5)}
    blank = []
    with sync.sync_playwright() as play:
        browser = getattr(play, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        page = browser.new_page(viewport={"width": 700, "height": 500})
        page.set_content("<div id=c style='width:600px;height:400px'></div>")
        if engine == "plotly":
            import plotly.offline

            page.add_script_tag(content=plotly.offline.get_plotlyjs())
        else:
            for name in ("vega", "vega-lite"):
                page.add_script_tag(path=Path(charts.__file__).parent / "vega" / f"{name}.min.js")

        def seen(made):
            if engine == "plotly":
                page.evaluate("f => Plotly.newPlot('c', f.data, {...f.layout, width: 600, height: 400}).then(() => 0)", json.loads(made.to_json()))
            else:
                page.evaluate("""async s => { const v = new vega.View(vega.parse(vegaLite.compile(s).spec), {renderer: 'svg',
                  container: '#c'}); await v.runAsync(); }""", {**made.to_dict(), "width": 500, "height": 300})
            return page.evaluate(SEEN)

        for what, df in frames.items():
            for kind in [k for k in ChartType if not k.cards]:
                for color in ("team", None):
                    for fmt in (ChartFormat(), *([LOG] if what != "below zero" else [])):
                        x = "team" if kind.one_dimension else "cat"
                        rows = df if color or kind.one_dimension else df.groupby("cat", as_index=False).sum(numeric_only=True)
                        split = None if kind.one_dimension else color
                        _, fmt2, _ = charts.instead(rows, kind, r, x, [SUM], split, fmt)
                        made = build(rows, kind, r, x, [SUM], split, fmt=fmt2)
                        if not seen(made):
                            blank.append((what, kind.value, split, "log" if fmt is LOG else "linear"))
        # Two measures, each with a chart and an axis of its own: what one shows without a log scale, it shows with it.
        for kind, color, first, own, *sides in itertools.product(MIXED, ("team", None), (None, ChartType.AREA), (None, *SERIES_CHARTS), AxisSide, AxisSide):
            rows = result(5, 90, 40) if color else result(5, 90, 40).groupby("cat", as_index=False).sum(numeric_only=True)
            marks = []
            for log in (False, True):
                fmt = ChartFormat(axes={s: AxisDef(log=log) for s in AxisSide},
                                  series={SUM.alias: Series(first, sides[0]), AVG.alias: Series(own, sides[1])})
                fmt = charts.instead(rows, kind, r, "cat", [SUM, AVG], color, fmt)[1]
                marks.append(seen(build(rows, kind, r, "cat", [SUM, AVG], color, fmt=fmt)))
            if marks[0] != marks[1]:
                blank.append((kind.value, color, first and first.value, own and own.value, *[s.value for s in sides], *marks))
        browser.close()
    assert blank == []
