"""Several measures with the first one split (``view.split_first``): its figures, worked by hand, both engines, a click,
and the pages. Off, the default: nothing is split."""

import json
import math
import re
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pytest
import yaml
from streamlit.testing.v1 import AppTest

from yamlboard import chart_table, charts, dashboards, settings, theme
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.schema import Aggregation, AxisDef, AxisSide, ChartFormat, ChartType, Empty, Grain, Report, Series, Share

APP = Path(__file__).parent.parent / "src" / "yamlboard" / "app.py"
STACKED = ChartType.COLUMN_STACKED
LINK = {"report": "c", "filters": {"cat": "cat"}}
YAML = {
    "id": "r", "title": "Tickets", "datasource": "db", "sql": "select * from t",
    "fields": [
        {"name": "day", "type": "date", "filterable": True, "groupable": True, "grains": "all"},
        {"name": "cat", "label": "Category", "filterable": True, "groupable": True},
        {"name": "hours", "type": "number", "label": "Hours", "measures": ["avg", "median"]},
        {"name": "person", "type": "integer", "label": "People", "measures": ["count_distinct"]}],
    "view": {"rows": ["day"], "grains": {"day": "month"}, "columns": ["cat"], "chart": "column-stacked", "split_first": True,
             "measures": [{"field": "*"}, {"field": "hours", "aggregation": "avg", "axis": "secondary"},
                          {"field": "person", "aggregation": "count_distinct"}]},
}
REPORT = Report.model_validate(YAML)
ROWS, AVG, PEOPLE = MEASURES = q.view_measures(REPORT)
SECOND = {AVG.alias: Series(None, AxisSide.SECONDARY)}
SPLIT = pd.DataFrame({"day": pd.to_datetime(["2026-01-01", "2026-01-01", "2026-03-01", "2026-03-01"]),
                      "cat": ["a", "b", "a", None], ROWS.alias: [3, 1, 1, 1]})
TOTALS = pd.DataFrame({"day": pd.to_datetime(["2026-01-01", "2026-03-01"]), AVG.alias: [20.0, 6.0], PEOPLE.alias: [3, 2]})
KINDS = [k for k in ChartType if charts.keeps_split(k, MEASURES, "cat")]


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """January: a 10, 10, 10 and b 50, an average of 20 (of the parts' averages, 30), 3 people (4 with the parts added
    up). February: nothing. March: a 4 and no category 8, an average of 6, 2 people."""
    path = str(tmp_path / "w.duckdb")
    with duckdb.connect(path) as con:
        con.execute("create table t(day date, cat text, hours double, person integer)")
        con.execute("insert into t values ('2026-01-02', 'a', 10, 1), ('2026-01-03', 'a', 10, 2), ('2026-01-04', 'a', 10, 3), "
                    "('2026-01-05', 'b', 50, 1), ('2026-03-02', 'a', 4, 1), ('2026-03-03', null, 8, 2)")
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"db": f"duckdb:///{path}"}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    return tmp_path


def write(folder, **view):
    (folder / "r.yml").write_text(yaml.safe_dump({**YAML, "view": {**YAML["view"], **view}}))


def board(**state):
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["advanced"] = True
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception and not at.error
    return at


def drawn(at):
    """Of each chart, the values of each measure drawn over the split one, by row group: {measure: {row group: value}}."""
    out = []
    for c in at.get("arrow_vega_lite_chart") or at.get("vega_lite_chart"):
        frames = [pa.ipc.open_stream(d.data.data).read_all().to_pandas() for d in c.proto.datasets]
        over = [f for f in frames if charts.WHOLE_ROW in f]
        out.append({f[charts.WHOLE_ROW].iloc[0]: {str(k): v for k, v in zip(f.iloc[:, 0], f.iloc[:, 1], strict=True) if pd.notna(v)}
                    for f in over})
    return out


def leaves(spec):
    return [leaf for layer in spec["layer"] for leaf in leaves(layer)] if "layer" in spec else [spec]


def filled(kind=STACKED, empty=Empty.GAPS, **kwargs):
    return charts.fill_split(SPLIT, TOTALS, kind, REPORT, "day", MEASURES, "cat", Grain.MONTH, empty, **kwargs)


def test_only_a_chart_with_a_split_and_several_measures():
    assert STACKED in KINDS and ChartType.LINE in KINDS and ChartType.BAR in KINDS
    assert not {ChartType.PIE, ChartType.DONUT, ChartType.KPI} & set(KINDS)
    assert not charts.keeps_split(STACKED, [ROWS], "cat") and not charts.keeps_split(STACKED, MEASURES, None)


@pytest.mark.parametrize("empty", list(Empty))
def test_the_others_keep_the_row_groups_own_value(empty):
    df, whole = filled(empty=empty)
    one = df.drop_duplicates("day").sort_values("day")
    assert whole and one[AVG.alias].dropna().tolist()[0] == 20 and one[AVG.alias].dropna().tolist()[-1] == 6
    assert (df.groupby("day")[AVG.alias].nunique() <= 1).all()  # on each of the row group's rows
    assert df.groupby("day")[ROWS.alias].sum().iloc[0] == 4


def test_an_empty_row_group_keeps_its_value():
    df = pd.DataFrame({"cat": ["a", None], "day": pd.to_datetime(["2026-01-01"] * 2), ROWS.alias: [1, 2]})
    totals = pd.DataFrame({"cat": ["a", None], AVG.alias: [1.0, 2.0]})
    out, _ = charts.fill_split(df, totals, STACKED, REPORT, "cat", [ROWS, AVG], "day", None)
    assert out.loc[out["cat"].isna() & out[ROWS.alias].notna(), AVG.alias].tolist() == [2.0]


def test_the_table():
    out = charts.split_table(SPLIT, TOTALS, REPORT, "day", "cat", MEASURES)
    assert list(out.columns) == ["day", "a", "b", "(empty)", AVG.alias, PEOPLE.alias]
    assert out[AVG.alias].tolist() == [20, 6] and out["a"].tolist() == [3, 1] and pd.isna(out["b"][1])


@pytest.mark.parametrize("second", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_vega(kind, second):
    x, color = ("day", "cat")
    spec = charts.build(filled(kind)[0], kind, REPORT, x, MEASURES, color, Grain.MONTH, selectable=True,
                        fmt=ChartFormat(series=SECOND if second else {})).to_dict()
    names = [leaf["name"] for leaf in leaves(spec) if "name" in leaf]
    assert len(names) == len(set(names)), "Vega draws nothing when two layers have one name"
    for p in spec["params"]:
        assert len(p["views"]) == 1 and p["views"][0] in names, "nor with a selection on two layers"
    fields = {p["name"]: p["select"]["fields"] for p in spec["params"]}
    assert fields[charts.ROW_CLICK] == ["day"]
    assert fields[charts.CLICK] == (["cat"] if kind in (ChartType.LINE, ChartType.AREA) else ["day", "cat"])
    two = second or kind in charts.PERCENT  # a share and a number have no axis in common
    assert ("resolve" in spec) == two
    lines = [leaf for leaf in leaves(spec) if leaf["encoding"].get("stroke", {}).get("field") == charts.WHOLE_ROW]
    assert len(lines) == 2


def alike():
    """A report of two fields with one label."""
    raw = json.loads(json.dumps(YAML))
    raw["fields"][2]["label"] = raw["fields"][3]["label"] = "Same"
    raw["fields"][3]["measures"] = ["avg"]
    raw["view"]["measures"] = [{"field": "*"}, {"field": "hours", "aggregation": "avg"}, {"field": "person", "aggregation": "avg"}]
    return Report.model_validate(raw)


@pytest.mark.parametrize("plotly", [False, True])
@pytest.mark.parametrize("color", ["cat", None])
@pytest.mark.parametrize("second", [Series(), Series(None, AxisSide.SECONDARY), Series(ChartType.LINE, AxisSide.SECONDARY)])
def test_two_measures_with_one_label(plotly, color, second):
    """Nothing refuses two fields with one label: each is drawn with its own values, name and colour."""
    if plotly:
        pytest.importorskip("plotly")
        from yamlboard import charts_plotly as engine
    else:
        engine = charts
    report = alike()
    measures = q.view_measures(report)
    base = SPLIT if color else TOTALS.assign(**{ROWS.alias: [4, 2]})
    df = base.assign(**{m.alias: [10.0 ** i] * len(base) for i, m in enumerate(measures) if i})
    names = charts.series_names(report, measures)
    assert list(names.values()) == ["Row count", "Average of Same (hours)", "Average of Same (person)"]
    made = engine.build(df, ChartType.COLUMN, report, "day", measures, color, Grain.MONTH,
                        fmt=ChartFormat(series={measures[2].alias: second}))
    if plotly:
        drawn = {t["name"]: t for t in made.to_plotly_json()["data"]}
        for i, m in enumerate(measures[1:], 1):
            assert {float(v) for v in drawn[names[m.alias]]["y"] if v is not None and not math.isnan(v)} == {10.0 ** i}
        looks = [str(drawn[names[m.alias]].get("line", {}).get("color") or drawn[names[m.alias]]["marker"]["color"]) for m in measures[1:]]
        assert len(set(looks)) == 2
        return
    spec = made.to_dict()
    scales = [c["scale"] for leaf in leaves(spec) for c in leaf.get("encoding", {}).values()
              if isinstance(c, dict) and {"domain", "range"} <= set(c.get("scale") or {})]
    assert scales
    for scale in scales:
        assert len(scale["domain"]) == len(set(scale["domain"])) == len(scale["range"]) == len(set(scale["range"]))
    if color is None:
        rows = [r for d in spec["datasets"].values() for r in d if charts.MEASURE in r]
        assert {r[charts.VALUE] for r in rows if r[charts.MEASURE] == names[measures[2].alias]} == {100.0}


def test_two_aggregations_called_alike_in_french():
    """The report's own ``moyenne``, beside the built-in average: two names, and each its own column of the table."""
    from yamlboard import i18n
    raw = json.loads(json.dumps(YAML))
    raw["aggregations"] = {"mine": {"function": "avg", "label": "moyenne", "types": ["number"]}}
    raw["fields"][2]["measures"] = ["avg", "mine"]
    raw["view"] = {"rows": ["day"], "measures": [{"field": "hours", "aggregation": a} for a in ("avg", "mine")]}
    report = Report.model_validate(raw)
    measures = q.view_measures(report)
    with i18n.spoken("fr"):
        assert len({charts.measure_label(report, m) for m in measures}) == 1
        names = charts.series_names(report, measures)
        table = chart_table.numbers(pd.DataFrame({"day": TOTALS["day"], **{m.alias: [1.0, 2.0] for m in measures}}), report,
                                    [q.Group("day", Grain.MONTH)], measures)
    assert [n.rsplit(" ", 1)[1] for n in names.values()] == ["(avg)", "(mine)"]
    assert list(table.columns)[1:] == list(names.values())


def test_unsplit_columns_on_two_axes_take_clicks_on_one_layer():
    """Vega stopped at "Duplicate signal name", and drew nothing."""
    df = TOTALS.assign(**{ROWS.alias: [4, 2]})
    spec = charts.build(df, STACKED, REPORT, "day", MEASURES, x_grain=Grain.MONTH, selectable=True,
                        fmt=ChartFormat(series=SECOND)).to_dict()
    names = [leaf["name"] for leaf in leaves(spec) if "name" in leaf]
    assert len(names) == 2 and spec["params"][0]["views"] == names[:1]


def test_the_click_names_a_layer_when_only_the_second_axis_has_columns():
    df = TOTALS.assign(**{ROWS.alias: [4, 2]})
    series = {ROWS.alias: Series(ChartType.LINE), PEOPLE.alias: Series(ChartType.LINE), **SECOND}
    spec = charts.build(df, ChartType.COLUMN, REPORT, "day", MEASURES, x_grain=Grain.MONTH, selectable=True,
                        fmt=ChartFormat(series=series)).to_dict()
    assert spec["params"][0]["views"] == [leaf["name"] for leaf in leaves(spec) if "name" in leaf]


@pytest.mark.parametrize("kind", KINDS)
def test_plotly(kind):
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    figure = charts_plotly.build(filled(kind)[0], kind, REPORT, "day", MEASURES, "cat", Grain.MONTH,
                                 fmt=ChartFormat(series=SECOND), measure_colors={"Average of Hours": "#123456"})
    over = [t for t in figure.data if t.name in ("Average of Hours", "Distinct count of People")]
    assert {t.name for t in figure.data if t not in over} == {"a", "b", "(empty)"} and len(over) == 2
    values = over[0].x if kind in charts.BARS else over[0].y
    assert [v for v in values if v is not None and not pd.isna(v)] == [20, 6]
    assert over[0].line.color == "#123456"
    assert ("xaxis2" if kind in charts.BARS else "yaxis2") in figure.layout


CATS = pd.DataFrame({"cat": ["a", "a", "b", "b", None], "day": pd.to_datetime(["2026-01-01", "2026-03-01"] * 2 + ["2026-01-01"]),
                     ROWS.alias: [1, 1, 5, 4, 3]})
CAT_TOTALS = pd.DataFrame({"cat": ["a", "b", None], AVG.alias: [10.0, 20.0, 30.0]})


@pytest.mark.parametrize("kind", [k for k in KINDS if k in charts.BANDED])
def test_plotly_joins_the_points_in_the_order_of_the_bars_by_value(kind):
    """The line crossed back over itself: b, (empty), a are the bars, and it ran a, b, (empty)."""
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    df, _ = charts.fill_split(CATS, CAT_TOTALS, kind, REPORT, "cat", [ROWS, AVG], "day", None)
    fmt = ChartFormat(sort_by_value=True, series={AVG.alias: Series(ChartType.LINE)})
    split = charts_plotly.build(df, kind, REPORT, "cat", [ROWS, AVG], "day", fmt=fmt)
    whole = CATS.groupby("cat", dropna=False, as_index=False)[ROWS.alias].sum().merge(CAT_TOTALS, on="cat")
    unsplit = charts_plotly.build(whole, kind, REPORT, "cat", [ROWS, AVG], fmt=fmt)
    for figure in (split, unsplit) if kind in charts.COMBO else (split,):  # unsplit bars take no line
        line = next(t for t in figure.data if t.name == "Average of Hours")
        bands, values = (line.y, line.x) if kind in charts.BARS else (line.x, line.y)
        axis = figure.layout.yaxis if kind in charts.BARS else figure.layout.xaxis
        assert list(bands) == list(axis.categoryarray) == ["b", "(empty)", "a"] and list(values) == [20, 30, 10]
        assert [c[0] for c in line.customdata] in (["b", "(empty)", "a"], [None] * 3)  # a click on the split's picks


SPLIT_SECOND = ChartFormat(series={ROWS.alias: Series(None, AxisSide.SECONDARY)},
                           axes={AxisSide.PRIMARY: AxisDef(suffix=" h"), AxisSide.SECONDARY: AxisDef(suffix=" t")})


@pytest.mark.parametrize("kind", [k for k in KINDS if k not in charts.PERCENT])
def test_vega_draws_the_others_over_a_split_on_the_second_axis(kind):
    spec = charts.build(filled(kind)[0], kind, REPORT, "day", [ROWS, AVG], "cat", Grain.MONTH, selectable=True,
                        fmt=SPLIT_SECOND).to_dict()
    channel, sides = ("x", ("top", "bottom")) if kind in charts.BARS else ("y", ("right", "left"))
    split, others = spec["layer"]
    assert "stroke" not in json.dumps([leaf["encoding"] for leaf in leaves(split)]), "the last drawn is on top"
    for group, side, title, unit in ((split, sides[0], "Row count", " t"), (others, sides[1], "Average of Hours", " h")):
        for leaf in leaves(group):
            value = leaf["encoding"][channel]
            assert (value["title"], value["axis"]["orient"], value["axis"]["grid"]) == (title, side, side == sides[1])
            assert unit in value["axis"]["labelExpr"]
    names = [leaf["name"] for leaf in leaves(spec) if "name" in leaf]
    assert len(names) == len(set(names)) and all(p["views"][0] in names for p in spec["params"])


@pytest.mark.parametrize("kind", [k for k in KINDS if k not in charts.PERCENT])
def test_plotly_draws_the_others_over_a_split_on_the_second_axis(kind):
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    figure = charts_plotly.build(filled(kind)[0], kind, REPORT, "day", [ROWS, AVG], "cat", Grain.MONTH, fmt=SPLIT_SECOND)
    letter = "x" if kind in charts.BARS else "y"
    main, second = figure.layout[f"{letter}axis"], figure.layout[f"{letter}axis2"]
    assert main.overlaying == f"{letter}2" and second.overlaying is None
    assert main.tickmode == "auto", "else its ticks are at the other axis's positions: 8.14549491777"
    assert (main.title.text, main.ticksuffix, second.title.text, second.ticksuffix) == ("Average of Hours", " h", "Row count", " t")
    assert second.side == ("top" if letter == "x" else "right")
    assert {t.name for t in figure.data if t[f"{letter}axis"] == f"{letter}2"} == {"a", "b", "(empty)"}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("own", [None, ChartType.COLUMN, ChartType.LINE, ChartType.AREA])
def test_parts_that_do_not_add_up_are_refused_as_the_chart_would_draw_them(kind, own):
    p90 = q.Measure("hours", Aggregation.P90)
    fmt = ChartFormat(series={p90.alias: Series(own)})
    shape = q.split_kind(kind, own)
    adds = shape.stacked or shape is ChartType.AREA
    assert bool(charts.adds_up(REPORT, kind, [p90, PEOPLE], "cat", fmt)) is adds
    assert charts.adds_up(REPORT, kind, [ROWS, p90], "cat", fmt) is None  # a line over the stack: its own value


def test_a_report_that_opens_on_parts_that_do_not_add_up_is_refused():
    hours = {**YAML["fields"][2], "measures": ["p90"]}
    raw = {**YAML, "fields": [*YAML["fields"][:2], hours, YAML["fields"][3]]}
    first, other = {"field": "hours", "aggregation": "p90"}, {"field": "*"}
    view = lambda **v: Report.model_validate({**raw, "view": {**YAML["view"], **v}})
    with pytest.raises(ValueError, match="p90 of 'hours' cannot be added up"):
        view(measures=[first, other])
    for fine in ({"measures": [other, first]}, {"measures": [first, other], "chart": "column"}):
        view(**fine)


@pytest.mark.parametrize(("chart", "own", "said", "advice"), [
    (ChartType.COLUMN, ChartType.AREA, True, "column or line"), (ChartType.LINE, ChartType.AREA, True, "column or line"),
    (STACKED, ChartType.AREA, True, "line"), (ChartType.AREA, ChartType.AREA, False, ""), (STACKED, None, False, ""),
    (STACKED, ChartType.COLUMN, False, ""), (ChartType.BAR_STACKED, ChartType.AREA, False, "")])
def test_the_area_named_is_the_measures_own(chart, own, said, advice):
    """With `chart: column`, the message said that a column chart adds up its parts, and to use a column."""
    hours = {**YAML["fields"][2], "measures": ["p90"]}
    first = {"field": "hours", "aggregation": "p90"} | ({"chart": own.value} if own else {})
    view = {**YAML["view"], "chart": chart.value, "measures": [first, {"field": "*"}]}
    with pytest.raises(ValueError, match="view") as e:
        Report.model_validate({**YAML, "fields": [*YAML["fields"][:2], hours, YAML["fields"][3]], "view": view})
    whole = str(e.value)
    assert ("view.measures: p90 of 'hours' has chart: area" in whole) is said
    assert (f"{'an' if chart is ChartType.AREA else 'a'} {chart.value} chart with a split adds up its parts" in whole) is not said
    assert f"use {advice} there" in whole or not said
    p90 = q.Measure("hours", Aggregation.P90)
    page = charts.adds_up(REPORT, chart, [p90, ROWS], "cat", ChartFormat(series={p90.alias: Series(own)}))
    assert ("drawn as an area" in page) is said and "cannot be added up" in page
    # What the message says to use is drawn.
    for other in [ChartType(c) for c in advice.split(" or ")] if advice else ():
        assert charts.adds_up(REPORT, chart, [p90, ROWS], "cat", ChartFormat(series={p90.alias: Series(other)})) is None


@pytest.mark.parametrize("selectable", [True, False])
@pytest.mark.parametrize("kind", [k for k in KINDS if k in charts.COMBO])
def test_vega_lets_the_pointer_through_an_area_to_the_parts_under_it(kind, selectable):
    """Vega-Lite leaves out of the pointer's way a mark with no tooltip, in a chart that has a selection; the area's line
    and points keep their tooltip."""
    fmt = ChartFormat(series={AVG.alias: Series(ChartType.AREA, AxisSide.SECONDARY)})
    build = lambda f: charts.build(filled(kind)[0], kind, REPORT, "day", [ROWS, AVG], "cat", Grain.MONTH, selectable=selectable,
                                   fmt=f).to_dict()
    spec = build(fmt)
    split, area, line, point = leaves(spec)
    assert [leaf["mark"]["type"] for leaf in (area, line, point)] == ["area", "line", "point"]
    assert "tooltip" not in area["encoding"] and all("tooltip" in leaf["encoding"] for leaf in (split, line, point))
    names = [leaf["name"] for leaf in leaves(spec) if "name" in leaf]
    assert spec["params"] and all(len(p["views"]) == 1 and p["views"][0] in names for p in spec["params"])
    assert (split["mark"].get("cursor") == "default") is not selectable
    assert ("params" in build(ChartFormat(series=SECOND))) is selectable  # no area: a dashboard's chart has none


def test_the_names_of_the_others_are_whole_in_a_narrow_cell():
    """Two in a row, "Distinct count of People" was cut by the chart's edge."""
    spec = charts.build(filled()[0], STACKED, REPORT, "day", MEASURES, "cat", Grain.MONTH, legend_width=250).to_dict()
    legend = next(leaf["encoding"]["stroke"]["legend"] for leaf in leaves(spec) if "stroke" in leaf["encoding"])
    assert (legend["orient"], legend["columns"]) == ("bottom", 1) and legend["labelLimit"] > 200


def test_what_a_plotly_click_picks():
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    part, point = {"customdata": ["2026-01", "a"]}, {"customdata": ["2026-01", None]}
    assert charts_plotly.clicked([part], ["day", "cat"], "day", "cat", True) == {"click": [{"day": "2026-01", "cat": "a"}]}
    assert charts_plotly.clicked([point], ["day", "cat"], "day", "cat", True) == {"click": [{"day": "2026-01"}]}


def test_the_colours_of_the_others_are_not_the_splits():
    used = charts.PALETTE[:3]
    hues = charts.over_palette(REPORT, [AVG, PEOPLE], used)
    assert not set(hues.values()) & set(used) and len(set(hues.values())) == 2
    assert charts.over_palette(REPORT, [AVG], used, {"Average of Hours": "#abcdef"}) == {"Average of Hours": "#abcdef"}


def test_the_setting_round_trips():
    plain = Report.model_validate({**YAML, "view": {**YAML["view"], "split_first": False}})
    for report, value in ((plain, True), (REPORT, False)):
        doc = settings.export({"r:split_first": value}, {"r": report})
        assert doc["reports"]["r"] == {"split_first": value}
        keys, skipped = settings.restore(json.dumps(doc), {"r": report})
        assert keys["r:split_first"] is value and not skipped
    bad = {"yamlboard_settings": 1, "reports": {"r": {"split_first": "yes"}}}
    keys, skipped = settings.restore(json.dumps(bad), {"r": plain})
    assert "r:split_first" not in keys and skipped


def test_the_page(folder):
    write(folder)
    at = board()
    assert at.toggle(key="r:split_first").value is True
    split, others = (c.value for c in at.code[:2])
    assert '"cat"' in split.split("GROUP BY")[1] and "avg" not in split.lower()
    assert '"cat"' not in others.split("GROUP BY")[1] and AVG.alias in others and PEOPLE.alias in others
    assert drawn(at) == [{"Average of Hours": {"2026-01": 20, "2026-03": 6},
                          "Distinct count of People": {"2026-01": 3, "2026-03": 2}}]
    assert "**Row count by day (month), split by Category, with Average of Hours and Distinct count of People**" in [
        m.value for m in at.markdown]
    at.toggle(key="r:split_first").set_value(False).run()
    assert not at.exception and '"cat"' not in at.code[0].value.split("GROUP BY")[1]
    assert "Several measures: not split by Category." in [c.value for c in at.caption]


def test_the_pivot(folder):
    write(folder)
    at = board()
    at.segmented_control(key="r:mode:advanced").set_value(["Pivot"]).run()
    assert not at.exception
    table = at.dataframe[0].value
    assert list(table.columns) == ["a", "b", "(empty)", "Average of Hours", "Distinct count of People"]
    assert table["Average of Hours"].tolist() == [20, 6] and table["Distinct count of People"].tolist() == [3, 2]


def test_the_pivots_row_groups_are_links(folder):
    write(folder)
    target = {**YAML, "id": "c", "title": "Category", "view": {"rows": ["day"]}}
    (folder / "c.yml").write_text(yaml.safe_dump(target))
    fields = [f | ({"link": LINK} if f["name"] == "cat" else {}) for f in YAML["fields"]]
    (folder / "r.yml").write_text(yaml.safe_dump({**YAML, "fields": fields, "view": {**YAML["view"], "rows": ["cat"], "columns": ["day"]}}))
    at = board(report="r")
    at.segmented_control(key="r:mode:advanced").set_value(["Pivot"]).run()
    assert not at.exception
    table = at.dataframe[0].value
    assert "report=" in table["cat"].iloc[0] and table["Average of Hours"].tolist() == [8.5, 50, 8]


def test_the_filters_apply_to_both_statements(folder):
    write(folder)
    at = board(**{"r:filters": [q.Filter("cat", "in", ("a",))]})
    assert drawn(at)[0]["Average of Hours"] == {"2026-01": 10, "2026-03": 4}


def test_off_by_default_a_report_is_drawn_as_before(folder):
    (folder / "r.yml").write_text(yaml.safe_dump({**YAML, "view": {k: v for k, v in YAML["view"].items() if k != "split_first"}}))
    at = board()
    assert at.toggle(key="r:split_first").value is False and len([c for c in at.code if "GROUP BY" in c.value]) == 1
    assert '"cat"' not in at.code[0].value.split("GROUP BY")[1]
    assert not re.search("split by", " ".join(m.value for m in at.markdown))


def test_a_dashboard(folder):
    write(folder)
    (folder / "dashboards").mkdir()
    cells = [{"report": "r"}, {"report": "r", "view": {"split_first": False}}, {"report": "r", "view": {"chart": "donut"}},
             {"report": "r", "view": {"chart": "bar-percent", "row": "cat", "column": "day"}}]
    (folder / "dashboards" / "d.json").write_text(json.dumps(
        {"yamlboard_dashboard": 1, "name": "D", "grid": {"columns": 2, "height": 300}, "cells": cells}))
    found, errors = dashboards.load_dir(folder / "dashboards")
    assert found and not errors
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception and not at.error
    over = drawn(at)
    assert [bool(o) for o in over] == [True, False, False, True]
    assert list(over[3]["Average of Hours"].values()) == [8.5, 50, 8]  # of the category's rows


def test_a_dashboards_colour_picker_opens_on_the_colours_drawn(folder):
    write(folder)
    (folder / "dashboards").mkdir()
    (folder / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "grid": {"columns": 2, "height": 300},
                                                              "cells": [{"report": "r"}]}))
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    at.switch_page("board_pages/dashboard.py").run()
    next(b for b in at.button if b.label.startswith(":material/edit:") or b.icon == ":material/edit:").click().run()
    assert not at.exception and not at.error
    split = charts.palette(REPORT, "cat", ["a", "b", "(empty)"])
    want = {"cat": split, charts.MEASURE: charts.over_palette(REPORT, [AVG, PEOPLE], split.values())}
    for field, hues in want.items():
        next(s for s in at.selectbox if (s.key or "").endswith("color_field")).set_value(field).run()
        for value, hue in hues.items():
            next(s for s in at.selectbox if (s.key or "").endswith(f"color_value:{field}")).set_value(value).run()
            assert at.color_picker[0].value.lower() == hue.lower(), value


def test_a_chart_with_no_rows_gives_the_colour_picker_no_colour(folder):
    """First in the grid, and its measures in other colours than the chart with rows: unsplit, they are the first ones."""
    write(folder)
    (folder / "none.yml").write_text(yaml.safe_dump({**YAML, "id": "none", "title": "None", "sql": "select * from t where false",
                                                     "view": {**YAML["view"], "split_first": False}}))
    (folder / "dashboards").mkdir()
    (folder / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "grid": {"columns": 2, "height": 300},
                                                              "cells": [{"report": "none"}, {"report": "r"}]}))
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    at.switch_page("board_pages/dashboard.py").run()
    next(b for b in at.button if b.icon == ":material/edit:" or b.label.startswith(":material/edit:")).click().run()
    assert not at.exception and not at.error
    next(s for s in at.selectbox if (s.key or "").endswith("color_field")).set_value(charts.MEASURE).run()
    picked = next(s for s in at.selectbox if (s.key or "").endswith(f"color_value:{charts.MEASURE}"))
    want = charts.over_palette(REPORT, [AVG, PEOPLE], charts.palette(REPORT, "cat", ["a", "b", "(empty)"]).values())
    assert sorted(picked.options) == sorted(want)
    picked.set_value("Average of Hours").run()
    assert at.color_picker[0].value.lower() == want["Average of Hours"].lower()


def test_the_export_keeps_its_columns(folder):
    write(folder)
    out = folder / "o.csv"
    assert main(["export", "r", "--reports", str(folder), "--format", "csv", "-o", str(out)]) in (0, None)
    assert out.read_text().splitlines()[0].count(",") == 3  # the row group and the three measures


def test_a_share_line_still_needs_one_measure():
    assert charts.no_share(REPORT, STACKED, MEASURES, "cat") == "it needs one measure"


# --- the theme, and the table of the chart ---------------------------------------------------------------------------


@pytest.fixture
def brand(tmp_path, monkeypatch):
    """A theme whose colours are close to yamlboard's own line, light and dark."""
    def side(mode):
        path = tmp_path / "theme.yml"
        path.write_text(yaml.safe_dump({mode: {"charts": ["#C2185B", "#0F766E", "#B8174F"] if mode == "light" else
                                               ["#FF8AB0", "#2DD4BF", "#F77FA8"]}}))
        monkeypatch.setenv(theme.VAR, str(path))
        theme._read.cache_clear()
    yield side
    theme._read.cache_clear()


def far(a, b):
    return math.dist(theme._rgb(a), theme._rgb(b)) >= theme.APART


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_the_lines_follow_the_theme_and_stay_apart_from_the_columns(brand, mode):
    brand(mode)
    for n in range(1, 9):
        used = theme.series()[:n]
        hues = list(charts.over_palette(REPORT, [AVG, PEOPLE], used).values())
        assert hues[0] != hues[1]
        if n < 7:  # past that, few colours are left: the furthest
            assert all(far(h, u) for h in hues for u in used) and far(*hues), (n, hues)
    assert charts.over_palette(REPORT, [AVG], theme.series()[2:])["Average of Hours"] in theme.series()[:2]


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_both_engines_draw_the_lines_in_the_themes_colours(brand, mode):
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    brand(mode)
    df, _ = charts.fill_split(SPLIT, TOTALS, STACKED, REPORT, "day", MEASURES, "cat", Grain.MONTH)
    split = charts.palette(REPORT, "cat", ["a", "b", "(empty)"])
    want = charts.over_palette(REPORT, [AVG, PEOPLE], split.values())
    args = (df, STACKED, REPORT, "day", MEASURES, "cat", Grain.MONTH)
    figure = charts_plotly.build(*args)
    assert {t.name: t.line.color for t in figure.data if t.type == "scatter"} == want
    spec = json.dumps(charts.build(*args).to_dict())
    assert all(hue in spec for hue in want.values())


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_a_share_line_stays_apart_from_the_columns(brand, mode):
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    assert charts.line_color(REPORT, "cat", ["a", "b"], None) == theme.LINE["light"]  # without a theme, as before
    brand(mode)
    df, _ = charts.add_share(SPLIT, STACKED, REPORT, "day", [ROWS], "cat", ChartFormat(share=Share("cat", ("a",))))
    line = charts_plotly.build(df, STACKED, REPORT, "day", ROWS, "cat").data[-1].line.color
    assert all(far(line, u) for u in theme.series()[:3])
    assert line in json.dumps(charts.build(df, STACKED, REPORT, "day", ROWS, "cat").to_dict())


def test_the_table_has_a_row_group_once():
    df, _ = charts.fill_split(SPLIT, TOTALS, STACKED, REPORT, "day", MEASURES, "cat", Grain.MONTH)
    groups = [q.Group("day", Grain.MONTH), q.Group("cat")]
    table = chart_table.numbers(df, REPORT, groups, MEASURES, STACKED)
    assert table.columns.tolist() == ["day", "a: Row count", "a: Row count (%)", "b: Row count", "b: Row count (%)", "(empty): Row count",
                                      "(empty): Row count (%)", "Average of Hours", "Distinct count of People"]
    rows = {r[0]: [None if pd.isna(v) else v for v in r[1:]] for r in table.itertuples(index=False)}
    assert rows["2026-01"] == [3, 75, 1, 25, None, None, 20, 3]
    assert rows["2026-03"] == [1, 50, None, None, 1, 50, 6, 2]
    assert rows["2026-02"] == [None] * 8
