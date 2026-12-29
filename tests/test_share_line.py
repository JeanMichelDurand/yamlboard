"""The share line (``view.share``): its figures, worked by hand, where it is refused, both engines, and the pages."""

import json
from pathlib import Path

import duckdb
import pandas as pd
import pytest
from pydantic import ValidationError

from yamlboard import charts, dashboards, settings
from yamlboard import query as q
from yamlboard.schema import Aggregation, AxisDef, AxisSide, ChartFormat, ChartType, Empty, Grain, Report, Share

APP = Path(__file__).parent.parent / "src" / "yamlboard" / "app.py"
STACKED = ChartType.COLUMN_STACKED
SHARE = {"values": ["Incident", "Problem"], "label": "% bad"}


def report(share=None, **view):
    return Report.model_validate({
        "id": "t", "title": "T", "datasource": "db", "sql": "select 1",
        "fields": [{"name": "day", "type": "date", "label": "Day", "filterable": True, "groupable": True, "grains": "all"},
                   {"name": "cat", "label": "Category", "filterable": True, "groupable": True},
                   {"name": "level", "type": "integer", "groupable": True},
                   {"name": "hours", "type": "integer", "label": "Hours", "measures": ["sum", "avg"]}],
        "view": {"rows": ["day"], "columns": ["cat"], "chart": "column-stacked", "grains": {"day": "month"}}
        | ({"share": share} if share else {}) | view})


ROWS, SUM, AVG = q.Measure(), q.Measure("hours", Aggregation.SUM), q.Measure("hours", Aggregation.AVG)


def frame(*rows, measure=ROWS, split="cat"):
    df = pd.DataFrame(rows, columns=["day", split, measure.alias])
    return df.assign(day=pd.to_datetime(df["day"]))


def shared(df, values, kind=STACKED, measures=(ROWS,), split="cat", **kwargs):
    return charts.add_share(df, kind, report(), "day", list(measures), split,
                            ChartFormat(share=Share(split, tuple(values))), **kwargs)


def line(df, *args, **kwargs):
    out, _ = shared(df, *args, **kwargs)
    return [None if pd.isna(v) else round(v, 3) for v in charts.split_share(out, "day")[1][charts.LINE]]


THREE = frame(("2026-01-01", "Incident", 3), ("2026-01-01", "Problem", 1), ("2026-01-01", "Request", 4),
              ("2026-02-01", "Request", 5),
              ("2026-03-01", "Incident", 0), ("2026-03-01", "Request", 0))


def test_the_figures_by_hand():
    """(3 + 1) / 8; rows but none listed: 0%; a total of zero: a gap."""
    assert line(THREE, ["Incident", "Problem"]) == [50.0, 0.0, None]
    assert line(THREE, ["Request"]) == [50.0, 100.0, None]


def test_the_measure_decides():
    df = frame(("2026-01-01", "Incident", 30), ("2026-01-01", "Request", 10), ("2026-02-01", "Incident", None),
               measure=SUM)
    assert line(df, ["Incident"], measures=[SUM]) == [75.0, None]    # the hours, and no hours at all


def test_empty_and_look_alike_values():
    df = frame(("2026-01-01", None, 1), ("2026-01-01", "(empty)", 2), ("2026-01-01", "x", 5))
    assert line(df, [None]) == [12.5]
    assert line(df, ["(empty)"]) == [25.0]


def test_integers_read_as_floats():
    df = frame(("2026-01-01", 1, 1), ("2026-01-01", None, 1), ("2026-01-01", 2, 2), split="level")
    assert df["level"].dtype == float
    assert line(df, [1], split="level") == [25.0]


def test_a_negative_amount_has_no_share():
    df = frame(("2026-01-01", "Incident", 30), ("2026-01-01", "Request", -20), ("2026-02-01", "Incident", 1), measure=SUM)
    out, notes = shared(df, ["Incident"], measures=[SUM])
    assert line(df, ["Incident"], measures=[SUM]) == [None, 100.0]   # not 300%
    assert notes == ["Share of Incident: 1 without a share, for a negative amount."]
    assert out[SUM.alias].tolist() == [30, -20, 1]


def test_a_cut_result_leaves_its_last_group_out():
    assert line(THREE.head(4), ["Request"], truncated=True) == [50.0, None]


def test_a_value_that_is_not_there_is_said():
    assert shared(THREE, ["Incident", "Typo"])[1] == ["Share of Incident, Typo: not in these rows: Typo."]


def test_a_period_filled_in_is_a_gap_and_the_totals_stay():
    df, _ = shared(frame(("2026-01-01", "Incident", 1), ("2026-01-01", "Request", 3), ("2026-03-01", "Incident", 1)),
                   ["Incident"])
    filled = charts.fill(df, STACKED, report(), "day", [ROWS], "cat", Grain.MONTH, Empty.ZERO, None)
    bars, over = charts.split_share(filled, "day")
    assert [None if pd.isna(v) else v for v in over.sort_values("day")[charts.LINE]] == [25.0, None, 100.0]
    assert charts.LINE not in bars


@pytest.mark.parametrize(("kind", "measures", "split", "why"), [
    (ChartType.PIE, [ROWS], None, "columns only"), (ChartType.BAR_STACKED, [ROWS], "cat", "columns only"),
    (ChartType.LINE, [ROWS], "cat", "columns only"), (STACKED, [ROWS, SUM], None, "one measure"),
    (STACKED, [AVG], "cat", "cannot be added up"), (STACKED, [ROWS], None, "not split")])
def test_no_line_and_why(kind, measures, split, why):
    df = pd.DataFrame({"day": [], "cat": []} | {m.alias: [] for m in measures})
    out, notes = charts.add_share(df, kind, report(), "day", measures, split, ChartFormat(share=Share("cat", ("a",))))
    assert out is df and len(notes) == 1 and why in notes[0]


def test_the_default_label_is_short():
    assert charts.share_label(Share("c", ("a", None))) == "Share of a, (empty)"
    assert charts.share_label(Share("c", tuple("abcde"))) == "Share of a, b, c +2"
    assert len(charts.share_label(Share("c", ("x" * 99,)))) < 60


@pytest.mark.parametrize(("share", "view", "why"), [
    ({"values": []}, {}, "at least 1"), ({"values": None}, {}, "at least 1"), ({"label": "x"}, {}, "values"),
    (SHARE, {"columns": []}, "no split"), (SHARE, {"rows": ["cat"], "columns": ["day"]}, "is a date"),
    ({"values": ["x"]}, {"columns": ["level"]}, "view.share")])
def test_refused_at_load(share, view, why):
    with pytest.raises(ValidationError, match=why):
        report(share, **view)


def test_one_value_and_null_are_read():
    assert report({"values": "Incident"}).view.share.values == ("Incident",)
    assert report({"values": [None]}).view.chart_format().share == Share("cat", (None,))


# -- both engines

def drawn(engine, kind=STACKED, axis=None, **kwargs):
    r = report(SHARE)
    fmt = ChartFormat(axes={AxisSide.SECONDARY: axis} if axis else {}, share=r.view.chart_format().share)
    df, _ = charts.add_share(THREE, kind, r, "day", [ROWS], "cat", fmt)
    return engine.build(df, kind, r, "day", [ROWS], "cat", Grain.MONTH, None, None, fmt=fmt, **kwargs)


def test_vega_lite_draws_the_line_on_the_right():
    spec = drawn(charts, selectable=True).to_dict()
    bars, over = spec["layer"]
    assert over["mark"]["type"] == "line" and spec["resolve"] == {"scale": {"y": "independent"}}
    y = over["encoding"]["y"]
    assert y["scale"]["domain"] == [0, 100] and y["axis"]["orient"] == "right" and y["title"] == "% bad"
    assert [t["title"] for t in over["encoding"]["tooltip"]] == ["Day", "% bad", "Row count, those values", "Row count, all"]
    rows = spec["datasets"][over["data"]["name"]]
    assert [(r["day"], r["__line"], r["__part"], r["__whole"]) for r in rows] == [
        ("2026-01", 50, 4, 8), ("2026-02", 0, 0, 5), ("2026-03", None, None, None)]
    assert "__line" not in json.dumps(bars)
    click, legend = spec["params"]
    assert click["views"] == legend["views"] == [bars["name"]]
    assert "__line" in click["select"]["on"] and legend["select"]["fields"] == ["cat"]


def test_the_name_goes_under_a_narrow_chart():
    where = [drawn(charts, legend_width=w).to_dict()["layer"][1]["encoding"]["stroke"]["legend"]["orient"]
             for w in (640, 300)]
    assert where == ["top", "bottom"]


def test_vega_lite_shares_the_axis_of_a_percent_chart():
    spec = drawn(charts, ChartType.COLUMN_PERCENT).to_dict()
    assert "resolve" not in spec
    assert [r["__line"] for r in spec["datasets"][spec["layer"][1]["data"]["name"]]] == [0.5, 0, None]


def test_plotly_draws_the_same():
    pytest.importorskip("plotly.graph_objects")
    from yamlboard import charts_plotly

    fig = drawn(charts_plotly)
    over = fig.data[-1]
    assert (over.name, over.yaxis, over.connectgaps) == ("% bad", "y2", False)
    assert [None if v is None or pd.isna(v) else v for v in over.y] == [50, 0, None]
    assert all(c[0] is None and c[1] is None for c in over.customdata)    # a click picks nothing
    assert fig.layout.yaxis2.side == "right"
    percent = drawn(charts_plotly, ChartType.COLUMN_PERCENT).data[-1]
    assert percent.yaxis in (None, "y") and list(percent.y)[:2] == [0.5, 0]


def test_the_secondary_axis_formats_it():
    own, lo, hi = charts.share_axis(AxisDef(min=20, max=60, decimals=1, suffix=" of all", units="thousands", log=False))
    assert (lo, hi, own.decimals, own.suffix, own.units.value) == (20, 60, 1, "% of all", "none")
    assert charts.share_axis(AxisDef(min=150))[1:] == (0, 100)
    y = drawn(charts, axis=AxisDef(max=60)).to_dict()["layer"][1]["encoding"]["y"]
    assert y["scale"]["domain"] == [0, 60]


# -- the reader's choice

def test_the_reader_s_values_travel():
    r = report(SHARE)
    assert settings.format_of({}, r)[0].share == Share("cat", ("Incident", "Problem"), "% bad")
    assert settings.format_of({"t:col": "level"}, r)[0].share is None             # another split
    state = {"t:col": "cat", "t:share:cat": ["Request", None]}
    assert settings.format_of(state, r)[0].share == Share("cat", ("Request", None))
    doc = settings.export(state, {"t": r})
    assert doc["reports"]["t"]["share"] == {"cat": ["Request", None]}
    keys, skipped = settings.restore(json.dumps(doc), {"t": r})[:2]
    assert keys["t:share:cat"] == ["Request", None] and not skipped
    assert settings.format_of(state | {"t:share:cat": []}, r)[0].share is None    # taken away, and kept so
    assert settings.export({"t:share:cat": []}, {"t": r})["reports"]["t"]["share"] == {"cat": []}


@pytest.mark.parametrize("bad", [{"day": ["x"]}, {"nope": ["x"]}, {"level": ["x"]}, {"cat": "x"}, {"cat": [{"a": 1}]}, ["x"]])
def test_a_wrong_share_in_a_file_is_left_out(bad):
    r = report()
    doc = settings.export({"t:share:cat": ["x"]}, {"t": r})
    doc["reports"]["t"]["share"] = bad
    keys, skipped = settings.restore(json.dumps(doc), {"t": r})[:2]
    assert not [k for k in keys if ":share:" in k] and skipped


def test_a_view_written_as_yaml_loads_back():
    r = report(SHARE)
    out = settings.view_of({"t:row": "day", "t:col": "cat", "t:share:cat": ["Request"]}, r)
    assert out["share"] == {"values": ["Request"]}


def test_a_dashboard_cell_keeps_it():
    r = report(SHARE)
    assert dashboards.plan(dashboards.Cell("t", view={}), r).fmt.share.label == "% bad"
    assert dashboards.plan(dashboards.Cell("t", view={"share": {"cat": ["Request"]}}), r).fmt.share.values == ("Request",)


# -- the pages

TICKETS = """
id: t
title: T
datasource: db
sql: |
  select date '2026-01-01' + cast(i % 90 as integer) as day, i % 5 as hours,
         ['Incident','Problem','Request','Change'][1 + cast(hash(i) % 4 as integer)] as cat
  from range(4000) r(i)
fields:
  - {name: day, type: date, label: Day, filterable: true, groupable: true, grains: all}
  - {name: cat, label: Category, filterable: true, groupable: true}
  - {name: hours, type: integer, label: Hours, measures: [sum, avg]}
view: {rows: [day], columns: [cat], grains: {day: month}, chart: column-stacked}
"""


@pytest.fixture
def page(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest

    (tmp_path / "datasources.yml").write_text('db: "duckdb:///:memory:"\n')
    (tmp_path / "t.yml").write_text(TICKETS)
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    return AppTest.from_file(str(APP), default_timeout=60)


def spec_of(at):
    assert not at.exception and not at.error
    return json.loads((at.get("arrow_vega_lite_chart") or at.get("vega_lite_chart"))[0].proto.spec)


def test_the_reader_picks_the_values(page):
    assert "layer" not in spec_of(page.run())                             # off by default
    picker = page.multiselect(key="t:share:cat")
    assert picker.options == ["Change", "Incident", "Problem", "Request"]
    assert len(spec_of(picker.set_value(["Incident", "Problem"]).run())["layer"]) == 2
    assert "Log scale" not in [c.label for c in page.checkbox if "secondary" in c.key]
    page.selectbox(key="t:chart").set_value(ChartType.LINE).run()
    assert any("it is drawn over columns only" in c.value for c in page.caption)
    page.selectbox(key="t:chart").set_value(ChartType.COLUMN).run()
    assert len(spec_of(page)["layer"]) == 2                               # the choice was kept


def test_the_figures_of_a_real_query():
    db = duckdb.connect()
    r = Report.model_validate(__import__("yaml").safe_load(TICKETS))
    df = db.execute(f"select date_trunc('month', day) as day, cat, count(*) as {ROWS.alias} from ({r.sql}) group by 1, 2 "
                    "order by 1, 2").df()
    out, notes = charts.add_share(df, STACKED, r, "day", [ROWS], "cat", ChartFormat(share=Share("cat", ("Incident", "Problem"))))
    truth = db.execute("select 100.0 * count(*) filter (where cat in ('Incident', 'Problem')) / count(*) "
                       f"from ({r.sql}) group by date_trunc('month', day) order by date_trunc('month', day)").fetchall()
    assert charts.split_share(out, "day")[1][charts.LINE].tolist() == pytest.approx([v for v, in truth]) and not notes


def test_a_second_axis_is_one_click_away(page):
    page.run()
    assert not [b for b in page.button if b.key == "t:second_axis"]
    page.multiselect(key="t:measures").set_value(["count", "sum_hours"]).run()
    page.button(key="t:second_axis").click().run()
    assert page.session_state["t:series_axis:sum_hours"] is AxisSide.SECONDARY
    spec = spec_of(page)
    assert spec["resolve"] == {"scale": {"y": "independent"}}
    assert sorted(layer["mark"]["type"] for layer in spec["layer"]) == ["bar", "line"]   # two columns: one hides the other
    assert not [b for b in page.button if b.key == "t:second_axis"]


def test_the_dev_app_draws_it(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest

    (tmp_path / "t.yml").write_text(TICKETS.replace("chart: column-stacked}", "chart: column-stacked, share: {values: Incident}}"))
    monkeypatch.setenv("YAMLBOARD_DEV_URL", "duckdb:///:memory:")
    monkeypatch.setenv("YAMLBOARD_DEV_YAML", str(tmp_path / "t.yml"))
    at = AppTest.from_file(str(APP.parent / "dev.py"), default_timeout=60).run()
    assert len(spec_of(at.switch_page("dev_pages/report.py").run())["layer"]) == 2
