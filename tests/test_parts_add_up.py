"""What the board says of a chart whose parts do not add up, drawn as picked, and ``view.parts_add_up``, with which the author of
a report says that they do. Its figures are worked by hand."""

import json
import re
from pathlib import Path

import duckdb
import pandas as pd
import pytest
import streamlit as st
import yaml
from streamlit.testing.v1 import AppTest

from yamlboard import alerts, chart_table, charts, dashboard_figures, dashboard_mail, reader_alerts, settings
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.dashboards import load as load_dashboard
from yamlboard.engine import Workspace
from yamlboard.schema import (
    Aggregation,
    Alert,
    AxisSide,
    ChartFormat,
    ChartType,
    Empty,
    Grain,
    Report,
    Series,
    Share,
)

APP = Path(__file__).parent.parent / "src" / "yamlboard" / "app.py"
OWN = {"gm": {"function": "geomean", "label": "Geometric mean", "types": ["number"]}}
AGGS = ["sum", "avg", "min", "max", "median", "count_distinct", "p90"]
YAML = {
    "id": "r", "title": "R", "datasource": "db", "sql": "select * from t",
    "fields": [
        {"name": "day", "type": "date", "filterable": True, "groupable": True, "grains": "all"},
        {"name": "cat", "label": "Category", "filterable": True, "groupable": True},
        {"name": "team", "label": "Team", "filterable": True, "groupable": True},
        {"name": "n", "type": "number", "label": "N", "measures": AGGS}],
    "view": {"rows": ["cat"], "columns": ["team"], "chart": "column-stacked",
             "measures": [{"field": "n", "aggregation": "count_distinct"}]},
}
SUM, AVG, MIN, MAX, MEDIAN, PEOPLE, P90 = (q.Measure("n", Aggregation(a)) for a in AGGS)
FALSE = [AVG, MIN, MAX, MEDIAN, PEOPLE]
VOUCHABLE = [AVG, MIN, MAX, PEOPLE]
PLAIN = ChartFormat()


def report(m=PEOPLE, *more, **view):
    measures = [{"field": x.field, "aggregation": x.aggregation.value} for x in (m, *more)]
    return Report.model_validate({**YAML, "view": {**YAML["view"], "measures": measures, **view}})


def rows(m=PEOPLE, two=True):
    """Two categories; in each, two teams, or one."""
    cells = [("a", "x", 1), ("a", "y", 2), ("b", "x", 3)] if two else [("a", "y", 2), ("b", "x", 3)]
    return pd.DataFrame(cells, columns=["cat", "team", m.alias])


def instead(kind, m=PEOPLE, r=None, color="team", df=None, x="cat", fmt=PLAIN):
    ms = m if isinstance(m, list) else [m]
    return charts.instead(rows(ms[0]) if df is None else df, kind, r or report(), x, ms, color, fmt)


# --- the rule ------------------------------------------------------------------------------------------------------

TOTAL = "does not add up: compare the parts, their sum is not a real total."
SHARES = "does not add up: each share is of the sum of the parts shown, not of a real total."


@pytest.mark.parametrize("m", FALSE)
@pytest.mark.parametrize("kind, color, warning", [
    (ChartType.PIE, None, SHARES), (ChartType.DONUT, None, SHARES), (ChartType.COLUMN_PERCENT, "team", SHARES),
    (ChartType.BAR_PERCENT, "team", SHARES), (ChartType.COLUMN_STACKED, "team", TOTAL),
    (ChartType.BAR_STACKED, "team", TOTAL), (ChartType.AREA, "team", TOTAL)])
def test_the_chart_picked_and_a_line_that_warns(m, kind, color, warning):
    assert instead(kind, m, color=color) == (kind, PLAIN, f"{charts.measure_label(report(), m)} {warning}")


@pytest.mark.parametrize("m", FALSE)
def test_an_unsplit_stack_has_one_part_a_bar_and_nothing_that_does_not_add_up(m):
    for kind in (ChartType.COLUMN_PERCENT, ChartType.BAR_STACKED):
        assert instead(kind, m, color=None) == (kind, PLAIN, None)
        assert charts.unsplit_stack(kind, report(), [m], None).startswith("Nothing to stack yet")


@pytest.mark.parametrize("kind", list(ChartType))
@pytest.mark.parametrize("m", [SUM, q.Measure("*", Aggregation.COUNT)])
def test_a_sum_and_a_count_keep_their_chart(kind, m):
    assert instead(kind, m, color=None if kind.one_dimension else "team") == (kind, PLAIN, None)


def test_a_pie_by_date_stays():
    df = pd.DataFrame({"day": pd.to_datetime(["2026-01-01", "2026-02-01"]), AVG.alias: [1.0, 2.0]})
    assert instead(ChartType.PIE, AVG, x="day", color=None, df=df)[0] is ChartType.PIE


def test_a_stack_of_one_part_a_bar_has_no_total_to_warn_of():
    one = rows(MAX, two=False)
    assert instead(ChartType.BAR_STACKED, MAX, df=one) == (ChartType.BAR_STACKED, PLAIN, None)
    assert instead(ChartType.COLUMN_PERCENT, MAX, df=one)[2]  # 100% whatever the number
    assert instead(ChartType.AREA, MAX, df=one)[2]  # two areas, one on the other between two points
    assert instead(ChartType.AREA, MAX, df=one.head(1))[2] is None
    empty = pd.DataFrame({"cat": ["a", "a", None, None], "team": ["x", "y", "x", None], MAX.alias: [1, None, 2, None]})
    assert instead(ChartType.BAR_STACKED, MAX, df=empty)[2] is None  # a part with no value is none
    empty[MAX.alias] = [1, None, 2, 3]
    assert instead(ChartType.BAR_STACKED, MAX, df=empty)[2]  # no category, no team: values too


def test_of_several_measures_only_those_that_do_not_add_up_leave_the_stack():
    count, r = q.Measure("*", Aggregation.COUNT), report()
    df = pd.DataFrame({"cat": ["a"], count.alias: [3], SUM.alias: [6], AVG.alias: [2.0], MAX.alias: [3]})
    kind, fmt, said = instead(ChartType.COLUMN_STACKED, [count, SUM, AVG], r, None, df)
    assert kind is ChartType.COLUMN_STACKED and said == "Average of N does not add up: drawn as a line, not in the stack."
    assert charts.marks(kind, [count, SUM, AVG], fmt) == {count.alias: ChartType.COLUMN, SUM.alias: ChartType.COLUMN,
                                                          AVG.alias: ChartType.LINE}
    kind, fmt, said = instead(ChartType.COLUMN_PERCENT, [count, SUM, AVG, MAX], r, None, df)
    assert kind is ChartType.COLUMN_PERCENT and "do not add up: drawn as lines" in said
    assert fmt.axis_of(AVG.alias) is AxisSide.SECONDARY  # not on the shares' axis
    assert instead(ChartType.COLUMN_STACKED, [SUM, AVG], r, None, df) == (
        ChartType.COLUMN_STACKED, PLAIN, f"Average of N {TOTAL}")  # one that adds up is no stack
    assert instead(ChartType.BAR_STACKED, [count, SUM, AVG], r, None, df)[0] is ChartType.BAR_STACKED  # no line across


def test_each_axis_has_its_own_stack():
    df = pd.DataFrame({"cat": ["a"], SUM.alias: [6], AVG.alias: [2.0], MAX.alias: [3]})
    fmt = ChartFormat(series={AVG.alias: Series(None, AxisSide.SECONDARY)})
    assert instead(ChartType.COLUMN_STACKED, [SUM, AVG], color=None, df=df, fmt=fmt) == (ChartType.COLUMN_STACKED, fmt, None)
    assert instead(ChartType.COLUMN_STACKED, [SUM, AVG, MAX], color=None, df=df, fmt=fmt)[2]


@pytest.mark.parametrize("kind, own", [
    (ChartType.COLUMN_STACKED, None), (ChartType.COLUMN_STACKED, ChartType.AREA), (ChartType.AREA, None),
    (ChartType.AREA, ChartType.AREA), (ChartType.COLUMN, ChartType.AREA), (ChartType.COLUMN_PERCENT, None)])
def test_the_first_measure_split_alone_has_parts(kind, own):
    ms, fmt = [AVG, MAX], ChartFormat(series={AVG.alias: Series(own)})
    df = rows(AVG).assign(**{MAX.alias: 9})
    got, after, said = instead(kind, ms, df=df, fmt=fmt)
    assert said.startswith("Average of N does not") and (got, after) == (kind, fmt)
    assert instead(kind, [SUM, MAX], df=rows(SUM).assign(**{MAX.alias: 9}))[2] is None  # a line over it: its own value


@pytest.mark.parametrize("engine", ["charts", "charts_plotly"])
def test_both_engines_stack_it(engine):
    build = pytest.importorskip(f"yamlboard.{engine}").build
    made = build(rows(), instead(ChartType.COLUMN_STACKED)[0], report(), "cat", PEOPLE, "team")
    if engine == "charts":
        assert made.to_dict()["encoding"]["y"]["stack"] is True and "xOffset" not in made.to_dict()["encoding"]
    else:
        assert made.layout.barmode == "relative"


# --- the author's word ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("m", VOUCHABLE)
@pytest.mark.parametrize("kind, color", [(ChartType.PIE, None), (ChartType.COLUMN_STACKED, "team"), (ChartType.AREA, "team"),
                                         (ChartType.BAR_PERCENT, "team")])
def test_the_author_says_that_they_add_up(m, kind, color):
    assert instead(kind, m, report(m, chart=kind.value, parts_add_up=True), color) == (kind, PLAIN, None)


@pytest.mark.parametrize("kind", [ChartType.PIE, ChartType.COLUMN_STACKED])
def test_never_a_median_nor_a_percentile(kind):
    color = None if kind.one_dimension else "team"
    r = report(MEDIAN, chart=kind.value, parts_add_up=True)
    assert instead(kind, MEDIAN, r, color)[2]
    assert "of N cannot be added up" in charts.adds_up(r, kind, P90, color, x="cat")
    with pytest.raises(ValueError, match="p90 of 'n' cannot be added up"):
        report(P90, chart=kind.value, parts_add_up=True)


def test_it_holds_for_the_parts_of_the_view_alone():
    r = report(parts_add_up=True)
    assert instead(ChartType.BAR_STACKED, PEOPLE, r)[2] is None  # another chart of the same parts
    by_day = rows().rename(columns={"cat": "day"})
    assert instead(ChartType.COLUMN_STACKED, PEOPLE, r, x="day", df=by_day)[2] is None
    other = rows().rename(columns={"team": "cat", "cat": "team"})
    assert instead(ChartType.COLUMN_STACKED, PEOPLE, r, "cat", other, "team")[2]  # divided by another field
    assert instead(ChartType.PIE, PEOPLE, r, None)[2]  # by category: the view divides by team
    assert instead(ChartType.COLUMN_STACKED, AVG, r)[2]  # another measure


def test_of_several_measures_in_one_stack():
    r = report(MIN, MAX, columns=[], parts_add_up=True)
    df = pd.DataFrame({"cat": ["a"], MIN.alias: [1], MAX.alias: [2], AVG.alias: [1.5]})
    assert instead(ChartType.COLUMN_STACKED, [MIN, MAX], r, None, df)[2] is None
    assert "Average of N does not" in instead(ChartType.COLUMN_STACKED, [MIN, MAX, AVG], r, None, df)[2]


def test_a_function_of_ones_own_for_this_view():
    fields = [*YAML["fields"][:3], {**YAML["fields"][3], "measures": ["sum", "gm"]}]
    raw = {**YAML, "aggregations": OWN, "fields": fields}
    view = {**YAML["view"], "measures": [{"field": "n", "aggregation": "gm"}]}
    with pytest.raises(ValueError, match="gm of 'n' is not said to be additive"):
        Report.model_validate({**raw, "view": view})
    r = Report.model_validate({**raw, "view": {**view, "parts_add_up": True}})
    m = q.view_measures(r)[0]
    assert charts.adds_up(r, ChartType.COLUMN_STACKED, m, "team", x="cat") is None
    assert charts.adds_up(r, ChartType.PIE, m, None, x="cat")  # by category: not said


def test_the_share_line_and_the_order_of_the_bars():
    share = ChartFormat(share=Share("team", ("x",)), sort_by_value=True)
    df = pd.DataFrame({"cat": ["a", "b", "b"], "team": ["x", "x", "y"], PEOPLE.alias: [5, 3, 4]})
    known = report(parts_add_up=True)
    for r, line, order in ((report(), False, ["b", "a"]), (known, True, ["b", "a"])):
        out, said = charts.add_share(df, ChartType.COLUMN_STACKED, r, "cat", [PEOPLE], "team", share)
        assert (charts.LINE in out) is line and bool(said) is not line
        assert charts.by_value(df, ChartType.COLUMN_STACKED, r, "cat", PEOPLE, share, "team") == order
    assert charts.by_value(df, ChartType.COLUMN, report(), "cat", PEOPLE, share, "team") == ["a", "b"]  # side by side: the highest part
    assert out[charts.LINE].round(1).tolist() == [100, 42.9, 42.9]


def test_the_yaml_of_what_the_board_shows():
    r = report(parts_add_up=True)
    of = lambda **state: settings.view_of({f"r:{k}": v for k, v in state.items()}, r)
    assert of()["parts_add_up"] is True and of(chart=ChartType.BAR_STACKED)["parts_add_up"] is True
    for other in ({"col": "day"}, {"col": None}, {"chart": ChartType.PIE}, {"measures": [AVG.alias]}):
        assert "parts_add_up" not in of(**other), other  # nobody said it of these
    assert "parts_add_up" not in settings.view_of({}, report())


D, W, M, Q, Y = Grain.DAY, Grain.WEEK, Grain.MONTH, Grain.QUARTER, Grain.YEAR


@pytest.mark.parametrize("said, held", [(D, {D, W, M, Q, Y}), (W, {W}), (M, {M, Q, Y}), (Q, {Q, Y}), (Y, {Y}), (None, set())])
def test_the_word_holds_at_the_views_grain_and_coarser_ones(said, held):
    """Who came in one month only came in one quarter, and may have come on two days. No grain: nobody knows what they saw."""
    grains = {"grains": {"day": said.value}} if said else {}
    pie = report(rows=["day"], columns=[], chart="pie", parts_add_up=True, **grains)
    split = report(columns=["day"], parts_add_up=True, **grains)
    days = pd.DataFrame({"cat": ["a", "a"], "day": pd.to_datetime(["2026-01-01", "2027-01-01"]), PEOPLE.alias: [2, 3]})
    sort = ChartFormat(sort_by_value=True)
    two = pd.DataFrame({"cat": ["a", "b", "b"], "day": days["day"][[0, 0, 1]].tolist(), PEOPLE.alias: [5, 3, 4]})
    for grain in Grain:
        kept = grain in held
        assert bool(q.vouched(pie, ChartType.PIE, [PEOPLE], "day", None, grain)) is kept, grain
        kind, _, note = charts.instead(days, ChartType.PIE, pie, "day", [PEOPLE], None, ChartFormat(), grain)
        assert kind is ChartType.PIE and (note is None) is kept
        kind, _, note = charts.instead(days, ChartType.COLUMN_STACKED, split, "cat", [PEOPLE], "day", ChartFormat(), None, grain)
        assert kind is ChartType.COLUMN_STACKED and (note is None) is kept
        order = charts.by_value(two, ChartType.COLUMN_STACKED, split, "cat", PEOPLE, sort, "day", grain)
        assert order == ["b", "a"]  # by the height of the stack
    assert not q.vouched(pie, ChartType.PIE, [PEOPLE], "day", None)  # a caller that does not say


def test_the_only_grain_of_a_date_needs_no_word():
    fields = [{**f, "grains": ["month"]} if f["name"] == "day" else f for f in YAML["fields"]]
    r = Report.model_validate({**YAML, "fields": fields, "view": {**YAML["view"], "rows": ["day"], "columns": [], "chart": "pie",
                                                                "parts_add_up": True}})
    assert q.view_note(r) is None and q.vouched(r, ChartType.PIE, [PEOPLE], "day", None, M)


def test_an_own_aggregation_by_date_needs_the_grain():
    view = {"rows": ["day"], "columns": [], "chart": "pie", "parts_add_up": True, "measures": [{"field": "n", "aggregation": "gm"}]}
    doc = {**YAML, "aggregations": OWN, "fields": [{**f, "measures": [*AGGS, "gm"]} if f["name"] == "n" else f for f in YAML["fields"]]}
    with pytest.raises(ValueError, match=r"needs the grain they add up at: view\.grains\.day"):
        Report.model_validate({**doc, "view": view})
    r = Report.model_validate({**doc, "view": {**view, "grains": {"day": "month"}}})
    gm = q.view_measures(r)
    assert charts.adds_up(r, ChartType.PIE, gm, None, None, "day", M) is None
    assert "cannot be added up" in charts.adds_up(r, ChartType.PIE, gm, None, None, "day", D)


def test_the_yaml_keeps_the_word_at_its_grain():
    r = report(rows=["day"], columns=[], chart="pie", grains={"day": "month"}, parts_add_up=True)
    for grain, kept in ((M, True), (Y, True), (D, False), (W, False)):
        assert ("parts_add_up" in settings.view_of({"r:grain:day": grain}, r)) is kept, grain


@pytest.mark.parametrize("name, proposed", [("count_distinct", True), ("avg", False), ("min", False), ("max", False), ("median", False)])
def test_validate_proposes_the_key_where_parts_can_add_up(name, proposed):
    note = q.view_note(report(chart="area", rows=["day"], measures=[{"field": "n", "aggregation": name}]))
    assert note.startswith("view.chart: the parts of an area chart are added up")
    assert note.endswith("; if these parts do add up, set view.parts_add_up: true" if proposed else "their sum is not a real total")


def test_validate_asks_for_the_grain():
    pie = {"rows": ["day"], "columns": [], "chart": "pie"}
    assert q.view_note(report(**pie)).endswith("set view.parts_add_up: true and view.grains.day")
    assert q.view_note(report(**pie, parts_add_up=True)).endswith("if these parts do add up, set view.grains.day")
    assert q.view_note(report(**pie, parts_add_up=True, grains={"day": "month"})) is None


# --- the command line and the pages --------------------------------------------------------------------------------

@pytest.fixture
def folder(tmp_path, monkeypatch):
    """Category a: 1 and 1 in team x, 1 and 3 in y: 2 distinct values, 3 with the parts added up. Category b: 5 in x."""
    path = str(tmp_path / "w.duckdb")
    with duckdb.connect(path) as con:
        con.execute("create table t(day date, cat text, team text, n double)")
        con.execute("insert into t values ('2026-01-02', 'a', 'x', 1), ('2026-01-03', 'a', 'x', 1), ('2026-01-04', 'a', 'y', 1), "
                    "('2026-01-05', 'a', 'y', 3), ('2026-01-06', 'b', 'x', 5)")
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"db": f"duckdb:///{path}"}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    return tmp_path


def write(folder, **view):
    (folder / "r.yml").write_text(yaml.safe_dump({**YAML, "view": {**YAML["view"], **view}}))
    st.cache_resource.clear()  # the reports the pages keep


@pytest.mark.parametrize("view, warned", [
    ({}, "where a bar has several parts; if these parts do add up, set view.parts_add_up: true"),
    ({"parts_add_up": True}, None), ({"chart": "column"}, None),
    ({"chart": "pie", "measures": [{"field": "n", "aggregation": "median"}], "parts_add_up": True}, "their sum is not a real total"),
    ({"measures": [{"field": "n", "aggregation": "sum"}]}, None)])
def test_validate_warns_and_accepts(folder, capsys, view, warned):
    write(folder, **view)
    assert main(["validate", str(folder)]) == 0
    err = capsys.readouterr().err
    assert (warned in err) if warned else "add up" not in err
    if "measures" in view:
        assert "set view.parts_add_up" not in err


def board(query=None, page=None, **state):
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["advanced"] = True
    for k, v in state.items():
        at.session_state[k] = v
    for k, v in (query or {}).items():
        at.query_params[k] = v
    at.run()
    if page:
        at.switch_page(page).run()
    assert not at.exception and not at.error
    return at


def specs(at):
    return [json.loads(c.proto.spec) for c in at.get("arrow_vega_lite_chart") or at.get("vega_lite_chart")]


def said(at):
    """The warnings, each with its sign and above its chart."""
    found = [c.value for c in at.caption if "not add up" in c.value]
    assert all(c.startswith(":material/warning: **") for c in found)
    return [c.removeprefix(":material/warning: **").removesuffix("**").replace("\\", "") for c in found]


STACK, PIE = f"Distinct count of N {TOTAL}", f"Distinct count of N {SHARES}"


def test_the_page(folder):
    write(folder)
    at = board()
    assert said(at) == [STACK] and "xOffset" not in json.dumps(specs(at))
    at.selectbox(key="r:chart").set_value(ChartType.PIE).run()
    assert not at.exception and said(at) == [PIE]
    assert '"arc"' in json.dumps(specs(at)) and at.selectbox(key="r:chart").value is ChartType.PIE  # what was picked stays
    write(folder, parts_add_up=True)
    at = board()
    assert not said(at) and "xOffset" not in json.dumps(specs(at))
    at.selectbox(key="r:col").set_value("day").run()
    at.selectbox(key="r:row").set_value("team").run()
    assert not at.exception and said(at) == [STACK]  # a value may be there on two days


def test_a_reader_picks_a_finer_grain(folder):
    write(folder, rows=["day"], columns=[], chart="pie", grains={"day": "month"}, parts_add_up=True)
    at = board()
    for grain, lines in ((M, []), (D, [PIE]), (Y, [])):
        at.selectbox(key="r:grain:day").set_value(grain).run()
        assert not at.exception and said(at) == lines and '"arc"' in json.dumps(specs(at))


def test_a_link_and_a_saved_view(folder):
    link = {"report": "R", "r:chart": "Stacked bar"}
    saved = json.dumps({"yamlboard_settings": 1, "reports": {"r": {"chart": "bar-stacked"}}})
    for key, lines in ((False, [STACK]), (True, [])):
        write(folder, parts_add_up=key)
        at = board(link)
        assert said(at) == lines and at.selectbox(key="r:chart").value == "bar-stacked"
        r = Report.model_validate(yaml.safe_load((folder / "r.yml").read_text()))
        keys, skipped = settings.restore(saved, {"r": r})
        assert not skipped and said(board(**keys)) == lines


def test_a_dashboard(folder):
    write(folder, parts_add_up=True)
    (folder / "dashboards").mkdir()
    cells = [{"report": "r"}, {"report": "r", "view": {"row": "team", "column": "cat"}}, {"report": "r", "view": {"chart": "donut"}}]
    (folder / "dashboards" / "d.json").write_text(json.dumps(
        {"yamlboard_dashboard": 1, "name": "D", "grid": {"columns": 2, "height": 300}, "cells": cells}))
    at = board(page="board_pages/dashboard.py")
    assert len(specs(at)) == 3
    assert said(at) == [STACK, PIE]


def test_a_dashboards_grain(folder):
    write(folder, rows=["day"], columns=[], chart="pie", grains={"day": "month"}, parts_add_up=True)
    (folder / "dashboards").mkdir()
    for grain, lines in (("month", []), ("week", [PIE])):
        (folder / "dashboards" / "d.json").write_text(json.dumps(
            {"yamlboard_dashboard": 1, "name": "D", "settings": {"grain": grain}, "cells": [{"report": "r"}]}))
        st.cache_resource.clear()
        assert said(board(page="board_pages/dashboard.py")) == lines


@pytest.mark.parametrize("name, whole", [("sum", [6, 5]), ("avg", [1.5, 5]), ("min", [1, 5]), ("max", [3, 5]), ("median", [1, 5]),
                                         ("count_distinct", [2, 1]), ("p90", [2.4, 5])])
def test_the_pivot_asks_the_database_for_a_row_groups_own_value(folder, name, whole):
    write(folder, split_first=True, measures=[{"field": "*"}, {"field": "n", "aggregation": name}])
    at = board()
    at.segmented_control(key="r:mode:advanced").set_value(["Pivot"]).run()
    assert not at.exception
    table = at.dataframe[0].value
    assert table[table.columns[-1]].round(6).tolist() == whole and table["x"].tolist() == [2, 1]


def test_an_empty_cell_reads_zero_as_before():
    df = charts.fill(rows(), ChartType.COLUMN, report(), "cat", [PEOPLE], "team", empty=Empty.ZERO)
    assert df[PEOPLE.alias].tolist() == [1, 2, 3, 0]


EXAMPLES = Path(__file__).parents[1] / "examples"


def test_no_example_warns_of_its_chart():
    """Every report shipped under ``examples/``, whichever folder it is opened from."""
    written = {p.resolve() for p in EXAMPLES.rglob("*.yml") if re.search(r"^id: .*^view:", p.read_text("utf-8"), re.MULTILINE | re.DOTALL)}
    seen = {}
    for folder in sorted({p.parent for p in EXAMPLES.rglob("*.yml")}):
        seen |= {Path(r.path).resolve(): q.view_note(r) for r in Workspace.open(str(folder)).reports.values()}
    assert len(written) > 60 and not written - set(seen)
    assert {str(p.relative_to(EXAMPLES)): note for p, note in seen.items() if note} == {}


def test_the_shipped_catalog_keeps_its_chart(capsys):
    assert main(["validate", str(EXAMPLES / "reports")]) == 0
    assert "duckdb-catalog': view.chart" not in capsys.readouterr().err


# --- the chart's table, the emails and the alerts -------------------------------------------------------------------

def test_the_table_has_the_shares_the_chart_draws():
    r, by = report(), [q.Group("cat"), q.Group("team")]
    assert [c for c in chart_table.numbers(rows(), r, by, [PEOPLE], ChartType.COLUMN_PERCENT, PLAIN) if "%" in c]
    count = q.Measure("*", Aggregation.COUNT)  # the average leaves the stack: the shares are of the two others
    df = pd.DataFrame({"cat": ["a"], count.alias: [2], SUM.alias: [6], AVG.alias: [3.0]})
    kind, fmt, _ = instead(ChartType.COLUMN_PERCENT, [count, SUM, AVG], r, None, df)
    out = chart_table.numbers(df, r, by[:1], [count, SUM, AVG], kind, fmt)
    assert out.iloc[0].to_dict() == {"Category": "a", "Row count": 2, "Row count (%)": 25.0, "Sum of N": 6, "Sum of N (%)": 75.0,
                                     "Average of N": 3.0}


@pytest.mark.parametrize("kind, groups", [(ChartType.PIE, 1), (ChartType.COLUMN_PERCENT, 2), (ChartType.COLUMN_STACKED, 2),
                                          (ChartType.AREA, 2)])
def test_a_chart_that_is_refused_has_no_share_in_its_table(kind, groups):
    out = chart_table.numbers(rows(P90), report(), [q.Group("cat"), q.Group("team")][:groups], [P90], kind, PLAIN)
    assert not [c for c in out if "%" in c] and out[charts.measure_label(report(), P90)].tolist() == [1, 2, 3]


@pytest.fixture
def tables(monkeypatch):
    """What each chart's table is made of, on the pages."""
    made, numbers = [], chart_table.numbers
    monkeypatch.setattr(chart_table, "numbers", lambda *a: made.append(numbers(*a)) or made[-1])
    return made


def test_the_tables_of_the_pages(folder, tables):
    (folder / "dashboards").mkdir()
    (folder / "dashboards" / "d.json").write_text(json.dumps(
        {"yamlboard_dashboard": 1, "name": "D", "cells": [{"report": "r"}]}))
    for chart, columns in (("column-percent", ["cat", "team"]), ("pie", ["cat"])):
        for key in (False, True):  # the chart shows shares, and so does its table, with the author's word or a warning
            write(folder, chart=chart, columns=columns[1:], parts_add_up=key)
            for page in (None, "board_pages/dashboard.py"):
                tables.clear()
                board(page=page)
                assert tables and all(any("%" in c for c in t) for t in tables)


def mailed(folder, *cells):
    ws = Workspace.open(folder)
    d = load_dashboard(json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": list(cells)}))
    return dashboard_figures.panels(d, ws, None, dashboard_figures.Reads())


def test_an_email_says_it_as_the_board_does(folder):
    cells = [{"report": "r"}, {"report": "r", "view": {"chart": "pie"}}, {"report": "r", "view": {"chart": "column"}},
             {"report": "r", "view": {"row": "team", "column": "cat"}}]
    write(folder)
    stack, slices, plain, turned = mailed(folder, *cells)
    assert [p.note for p in (stack, slices, plain, turned)] == [STACK, PIE, "", STACK]
    assert stack.header == ("Category", "x", "y") and stack.rows == (("a", "1", "2"), ("b", "1", "–"))
    assert slices.rows == (("a", "2"), ("b", "1"))  # the database's own: 2, not the 3 of the parts
    assert PIE in dashboard_mail._section(slices, dashboard_mail._Colors())
    write(folder, parts_add_up=True)
    assert [p.note for p in mailed(folder, *cells)] == ["", PIE, "", STACK]


def test_an_email_of_a_finer_grain_and_of_no_row(folder):
    write(folder, rows=["day"], columns=[], chart="pie", grains={"day": "month"}, parts_add_up=True)
    day = {"report": "r", "view": {"grains": {"day": "day"}}}
    assert [p.note for p in mailed(folder, {"report": "r"}, day)] == [
        "", PIE]
    write(folder, rows=[], columns=[])
    [p] = mailed(folder, {"report": "r"})
    assert not p.failed and not p.note


def test_a_readers_alert_is_on_the_databases_own_value(folder):
    kept = {"name": "A", "measure": {"field": "n", "aggregation": "count_distinct"}, "when": {"above": 0}, "notify": ["you"]}
    for view in ({}, {"parts_add_up": True}, {"chart": "column"}):
        write(folder, **view)
        ws = Workspace.open(folder)
        r = ws.reports["r"]
        for by, expected in ((None, ["3"]), ("cat", ["1", "2"])):
            alert, asker = reader_alerts.load(r, reader_alerts.dump(Alert.model_validate(kept | ({"by": by} if by else {})), ()), None)
            assert sorted(x.value for x in alerts.evaluate(r, alert, ws.url(r), {}, asker).values()) == expected
