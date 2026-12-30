"""The Plotly engine: the same data, colours, order, axes and clicks as the Vega-Lite charts, and the choice of
engine for the whole board."""

from datetime import datetime

import pandas as pd
import pytest

from yamlboard import chart_engine, charts, cli
from yamlboard import query as q
from yamlboard.schema import Aggregation, AxisDef, AxisSide, ChartFormat, ChartType, Empty, Grain, Report, Series

go = pytest.importorskip("plotly.graph_objects")
from yamlboard import charts_plotly

REPORT = Report.model_validate({
    "id": "sales", "title": "Sales", "datasource": "d", "sql": "SELECT 1",
    "fields": [
        {"name": "day", "type": "date", "title": "Day", "group": True, "filter": True},
        {"name": "region", "type": "string", "title": "Region", "group": True, "filter": True,
         "colors": {"North": "#000000"}},
        {"name": "amount", "type": "number", "title": "Amount", "aggregations": ["sum", "avg"]},
    ],
})
AMOUNT = q.Measure("amount", Aggregation.SUM)
ROWS = pd.DataFrame({"day": [datetime(2026, 2, 1), datetime(2026, 1, 1), datetime(2026, 1, 1)],
                     "region": ["North", "North", "South"], AMOUNT.alias: [30.0, 10.0, 30.0]})


def build(kind, df=ROWS, measure=AMOUNT, color="region", **options):
    return charts_plotly.build(df, kind, REPORT, "day", measure, color, Grain.MONTH, **options)


def test_a_column_chart_groups_one_trace_per_split_value_in_period_order():
    fig = build(ChartType.COLUMN)
    assert [(t.type, t.name, t.marker.color) for t in fig.data] == [
        ("bar", "North", "#000000"), ("bar", "South", charts.PALETTE[1])]
    assert list(fig.data[0].x) == ["2026-01", "2026-02"] and list(fig.data[0].y) == [10.0, 30.0]
    assert list(fig.layout.xaxis.categoryarray) == ["2026-01", "2026-02"]
    assert fig.layout.barmode == "group"


def test_percent_bars_run_across_and_share_their_row():
    fig = build(ChartType.BAR_PERCENT)
    north = next(t for t in fig.data if t.name == "North")
    assert north.orientation == "h" and list(north.x) == [0.25, 1.0]
    assert fig.layout.xaxis.tickformat == ".0%" and fig.layout.yaxis.autorange == "reversed"
    assert north.customdata[0][-1] == "10 (25.0%)"


@pytest.mark.parametrize("kind", [ChartType.COLUMN_STACKED, ChartType.AREA])
def test_a_stack_has_its_first_value_on_top_and_first_in_the_legend(kind):
    assert [(t.name, t.legendrank) for t in build(kind).data] == [("South", 2), ("North", 1)]


@pytest.mark.parametrize("kind, order", [(ChartType.COLUMN_STACKED, ["avg", "sum"]), (ChartType.BAR_STACKED, ["sum", "avg"])])
def test_stacked_measures_keep_the_vega_order(kind, order):
    avg = q.Measure("amount", Aggregation.AVG)
    df = ROWS.drop_duplicates("day").assign(**{avg.alias: [3.0, 1.0]})
    names = {"sum": charts.measure_label(REPORT, AMOUNT), "avg": charts.measure_label(REPORT, avg)}
    fig = build(kind, df, [AMOUNT, avg], None)
    assert [t.name for t in fig.data] == [names[o] for o in order]
    assert min(fig.data, key=lambda t: t.legendrank).name == names["sum"]


def test_a_line_keeps_a_time_axis_in_utc_and_breaks_or_connects_at_an_empty_cell():
    fig = build(ChartType.LINE)
    assert fig.layout.xaxis.type == "date" and list(fig.layout.xaxis.ticktext) == ["2026-01", "2026-02"]
    assert list(fig.data[0].x) == ["2026-01-01 00:00:00", "2026-02-01 00:00:00"]
    assert fig.data[0].connectgaps is False and fig.data[0].mode == "lines+markers"
    assert build(ChartType.LINE, fmt=ChartFormat(empty=Empty.CONNECT)).data[0].connectgaps is True


def test_the_axis_format_scales_the_values_and_keeps_them_in_the_tooltip():
    fmt = ChartFormat(axes={AxisSide.PRIMARY: AxisDef(units="thousands", prefix="$", max=2000)})
    fig = build(ChartType.COLUMN, fmt=fmt)
    assert list(fig.data[0].y) == [0.01, 0.03]
    assert fig.layout.yaxis.ticksuffix == " k" and fig.layout.yaxis.tickprefix == "$"
    assert fig.layout.yaxis.autorangeoptions.maxallowed == 2.0 and fig.layout.yaxis.autorangeoptions.minallowed is None
    assert fig.data[0].customdata[0][-1] == "10"


def test_several_measures_take_their_own_mark_and_axis():
    avg = q.Measure("amount", Aggregation.AVG)
    df = ROWS.drop_duplicates("day").assign(**{avg.alias: [3.0, 1.0]})
    fmt = ChartFormat(series={avg.alias: Series(ChartType.LINE, AxisSide.SECONDARY)})
    fig = build(ChartType.COLUMN, df, [AMOUNT, avg], None, fmt=fmt)
    assert [(t.type, t.yaxis) for t in fig.data] == [("bar", None), ("scatter", "y2")]
    assert fig.layout.yaxis2.side == "right" and fig.layout.yaxis2.overlaying == "y"
    assert fig.data[0].customdata[0][0] == "2026-01" and fig.data[1].customdata[0][0] is None


def test_a_click_picks_what_the_vega_chart_picks():
    fig = build(ChartType.COLUMN)
    point = {"customdata": list(fig.data[1].customdata[0])}
    state = charts_plotly.clicked([point], ["day", "region"], "day", "region")
    assert charts.picked(ROWS, REPORT, state, "day", "region", Grain.MONTH) == [
        ("day", pd.Timestamp("2026-01-01"), Grain.MONTH), ("region", "South", None)]
    # A line's point picks its series only.
    assert charts_plotly.clicked([point], ["region"], "day", "region") == {"click": [{"region": "South"}]}


def test_a_long_line_has_points_to_click_though_it_draws_none():
    df = pd.concat([ROWS] * 25)
    assert build(ChartType.LINE, df).data[0].mode == "lines+markers"
    assert build(ChartType.LINE, df).data[0].marker.opacity == 0


def test_the_page_offers_only_the_clicks_the_engine_reports(monkeypatch):
    monkeypatch.setenv(chart_engine.VAR, "plotly")
    assert not chart_engine.reports_clicks(ChartType.PIE) and chart_engine.reports_clicks(ChartType.LINE)
    assert "legend" not in chart_engine.click_hint(False)
    assert "not the share line" in chart_engine.click_hint(False, share=True)
    monkeypatch.setenv(chart_engine.VAR, "vega")
    assert chart_engine.reports_clicks(ChartType.PIE) and "legend" in chart_engine.click_hint(False)
    assert "line" in chart_engine.click_hint(False) and "not the share line" in chart_engine.click_hint(False, share=True)


def test_a_value_of_the_data_is_never_read_as_markup():
    df = ROWS.assign(region='<a href="https://example.com">x</a>')
    fig = build(ChartType.COLUMN, df)
    assert fig.data[0].name.startswith("&lt;a href")
    pie = charts_plotly.build(df, ChartType.DONUT, REPORT, "region", AMOUNT)
    assert pie.data[0].labels[0].startswith("&lt;a") and pie.data[0].hole == 0.5


@pytest.mark.parametrize("kind", list(ChartType))
def test_every_chart_type_builds(kind):
    assert build(kind).to_json()


def test_the_engine_is_vega_unless_the_board_is_told_otherwise(monkeypatch):
    monkeypatch.delenv(chart_engine.VAR, raising=False)
    assert chart_engine.engine() == "vega"
    monkeypatch.setenv(chart_engine.VAR, "plotly")
    assert chart_engine.engine() == "plotly"
    monkeypatch.setenv(chart_engine.VAR, "bokeh")
    with pytest.raises(ValueError, match="bokeh"):
        chart_engine.engine()


@pytest.mark.parametrize("command", ["run", "dev"])
def test_charts_option_reaches_the_app(command, monkeypatch, tmp_path):
    seen = {}
    monkeypatch.delenv(chart_engine.VAR, raising=False)
    monkeypatch.setattr(cli, "_streamlit", lambda script, env, *a: seen.update(env) or 0)
    assert cli.main([command, "--charts", "plotly"]) == 0
    assert seen[chart_engine.VAR] == "plotly"


def test_lite_loads_plotly_only_when_chosen(tmp_path):
    from yamlboard.lite.build import build as build_site

    plain = build_site(tmp_path / "vega").read_text(encoding="utf-8")
    assert '"plotly"' not in plain and not (tmp_path / "vega/app/yamlboard/chart_engine.txt").exists()
    page = build_site(tmp_path / "plotly", charts="plotly").read_text(encoding="utf-8")
    assert '"plotly"' in page and "yamlboard/chart_engine.txt" in page
    assert (tmp_path / "plotly/app/yamlboard/chart_engine.txt").read_text(encoding="utf-8") == "plotly"


def test_the_board_draws_its_charts_with_plotly(monkeypatch):
    from streamlit.testing.v1 import AppTest

    def page():
        import pandas as pd

        from yamlboard import chart_engine
        from yamlboard import query as q
        from yamlboard.schema import ChartType, Report

        report = Report.model_validate({"id": "r", "title": "R", "datasource": "d", "sql": "SELECT 1", "fields": [
            {"name": "region", "type": "string", "group": True, "filter": True}]})
        chart_engine.show(pd.DataFrame({"region": ["North"], q.Measure().alias: [2]}), ChartType.COLUMN, report,
                          "region", q.Measure(), key="chart", on_pick=lambda state: None)

    monkeypatch.setenv(chart_engine.VAR, "plotly")
    app = AppTest.from_function(page).run()
    assert not app.exception
    assert len(app.get("plotly_chart")) == 1


def test_bars_by_value_are_in_vegas_order():
    df = pd.DataFrame({"region": ["A", "B", "C", "D", None], AMOUNT.alias: [1.0, 5.0, None, 5.0, 3.0], "avg_amount": 1.0})
    fmt = ChartFormat(sort_by_value=True)
    for kind, measure in ((ChartType.BAR, AMOUNT), (ChartType.COLUMN, AMOUNT),
                          (ChartType.COLUMN, [AMOUNT, q.Measure("amount", Aggregation.AVG)])):
        fig = charts_plotly.build(df, kind, REPORT, "region", measure, fmt=fmt)
        axis = fig.layout.yaxis if kind is ChartType.BAR else fig.layout.xaxis
        assert list(axis.categoryarray) == ["B", "D", "(empty)", "A", "C"]
        first = charts._measures(measure)[0]
        assert list(axis.categoryarray) == charts.by_value(df, kind, REPORT, "region", first, fmt)
        off = charts_plotly.build(df, kind, REPORT, "region", measure).layout
        assert list((off.yaxis if kind is ChartType.BAR else off.xaxis).categoryarray) == ["A", "B", "C", "D", "(empty)"]
