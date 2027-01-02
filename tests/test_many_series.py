"""A chart split into more values than it has colours: eight are named, the others are grey, on both engines and in the files."""

import random

import pandas as pd
import pytest

from yamlboard import chart_engine, charts, theme
from yamlboard.query import Measure
from yamlboard.schema import Aggregation, ChartType, Grain, parse_report

pytest.importorskip("plotly")
charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
AMOUNT, COUNT = Measure("amount", Aggregation.SUM), Measure("amount", Aggregation.COUNT)
REPORT = """
id: many
title: Many
sql: select 1
result_columns:
  - {name: day, type: date, groupable: true, grains: all}
  - {name: region, label: Region, groupable: true%s}
  - {name: amount, type: number, label: Amount, measures: [sum, count]}
"""
SPLIT = [ChartType.LINE, ChartType.AREA, ChartType.COLUMN, ChartType.COLUMN_STACKED, ChartType.COLUMN_PERCENT, ChartType.BAR, ChartType.BAR_STACKED]


def report(colors=""):
    return parse_report(REPORT % (f", colors: {{{colors}}}" if colors else ""))


def rows(sizes, months=3):
    """``sizes`` of each value over the months, a value of 10 being 10 each month."""
    made = [(pd.Timestamp(2026, m + 1, 1), name, float(size), 1) for m in range(months) for name, size in sizes.items()]
    random.Random(1).shuffle(made)
    return pd.DataFrame(made, columns=["day", "region", AMOUNT.alias, COUNT.alias])


def sizes(n):
    return {f"R{i:02}": i + 1 for i in range(n)}  # the last are the largest


def largest(df, asked=None, kind=ChartType.LINE, measures=(AMOUNT,), **given):
    return charts.largest(df, kind, asked or report(), "day", list(measures), "region", Grain.MONTH, **given)


def test_up_to_eight_values_nothing_changes():
    assert largest(rows(sizes(8))) is None
    assert largest(rows(sizes(9)), kind=ChartType.PIE) is None


def test_the_largest_are_named_in_the_legends_order():
    named = largest(rows(sizes(12)))
    assert list(named) == [f"R{i:02}" for i in range(4, 12)]
    assert list(named.values()) == theme.few()[:8]


def test_a_loss_counts_as_much_as_a_gain():
    assert "R00" in largest(rows(sizes(12) | {"R00": -50}))


def test_an_empty_value_and_empty_cells_count():
    df = rows(sizes(12) | {None: 90})
    df.loc[df["region"] == "R11", AMOUNT.alias] = None
    named = largest(df)
    assert "R11" not in named and len(named) == 8 and any(v not in sizes(12) for v in named)


def test_those_named_before_stay_with_their_colour_while_they_are_shown():
    before = largest(rows(sizes(12)))
    now = largest(rows({k: 100 - v for k, v in sizes(12).items() if k != "R11"}), before=before)  # the smallest are the largest now
    assert {v: now[v] for v in now if v in before} == {v: before[v] for v in before if v != "R11"}
    assert set(now) - set(before) == {"R00"} and now["R00"] == before["R11"]  # the colour that is free


@pytest.mark.parametrize("who", ["report", "reader"])
def test_a_colour_that_was_given_wins(who):
    asked = report("R00: '#123456'") if who == "report" else report()
    colors = None if who == "report" else {"R00": "#123456"}
    named = largest(rows(sizes(12)), asked, colors=colors)
    assert named["R00"] == "#123456" and len(named) == 8 and "R04" not in named
    hues = charts.few_hues(asked, "region", sizes(12), named, colors)
    assert hues["R00"] == "#123456" and hues["R01"] == theme.others() and hues["R11"] == named["R11"]


def test_every_value_given_a_colour_is_named():
    given = ", ".join(f"R{i:02}: '#1234{i:02}'" for i in range(10))
    named = largest(rows(sizes(12)), report(given))
    assert named == {f"R{i:02}": f"#1234{i:02}" for i in range(10)}  # past eight too, and the two largest are grey
    hues = charts.few_hues(report(given), "region", sizes(12), named)
    assert [hues[f"R{i:02}"] for i in range(12)] == [f"#1234{i:02}" for i in range(10)] + [theme.others()] * 2


@pytest.mark.parametrize("build", ["vega", "plotly"])
def test_with_a_colour_given_to_each_nothing_is_said_in_grey(build):
    """A legend left two out, under "8 of 10 named, the others in grey": none was."""
    asked, df = report(", ".join(f"R{i:02}: '#1234{i:02}'" for i in range(10))), rows(sizes(10))
    assert largest(df, asked) is None
    if build == "vega":
        text = str(charts.drawable(charts.build(df, ChartType.LINE, asked, "day", [AMOUNT], "region", Grain.MONTH)).to_dict())
        assert "named" not in text and "#123409" in text
    else:
        figure = charts_plotly.build(df, ChartType.LINE, asked, "day", [AMOUNT], "region", Grain.MONTH)
        assert [t.showlegend for t in figure.data] == [True] * 10 and figure.layout.legend.title.text is None


def test_a_colour_given_is_taken_from_who_had_it():
    before = largest(rows(sizes(12)))
    now = largest(rows(sizes(12)), before=before, colors={"R11": before["R05"]})
    assert now["R11"] == before["R05"] and len({h.upper() for h in now.values()}) == 8
    assert {v: now[v] for v in now if v not in ("R05", "R11")} == {v: before[v] for v in before if v not in ("R05", "R11")}


@pytest.mark.parametrize("side", [theme.LIGHT, theme.DARK])
def test_no_named_value_looks_like_the_others(monkeypatch, side):
    """The eighth colour of a chart is a grey: on a thin line, that of the values that are not named."""
    monkeypatch.setenv(theme.SIDE, side)
    assert theme.mode() == side
    named = list(largest(rows(sizes(30))).values())
    assert named[:7] == theme.series()[:7] and len(set(named)) == 8 and theme.series()[7] not in named
    page = theme.current().page(side)["background"]
    for hue in named:
        rgb = theme._rgb(hue)
        assert max(rgb) - min(rgb) >= 40
    assert theme.contrast(named[7], page) >= 3 and theme.apart([theme.others(), *named[:7]], [named[7], "#000000"]) == named[7]
    assert charts.palette(report(), "region", list(sizes(8))) == dict(zip(sizes(8), theme.SERIES[side], strict=True))  # as before


def test_a_themes_own_colours_keep_their_order(monkeypatch):
    own = ["#123A78", "#808080", "#B03A2E", "#1E8449", "#B7950B", "#6C3483", "#117A65", "#A04000"]
    monkeypatch.setattr(theme.Theme, "series", lambda self, side: own)
    assert theme.few()[:7] == [c for c in own if c != "#808080"] and theme.few()[-1] == "#808080"
    monkeypatch.setattr(theme.Theme, "series", lambda self, side: ["#222222", "#777777"])
    assert len(theme.few()) >= 2  # a theme of greys still has colours to name with


def test_a_measure_over_greys_is_no_grey():
    hues = charts.few_hues(report(), "region", sizes(30), largest(rows(sizes(30))))
    over = charts.over_palette(report(), [COUNT], hues.values())
    line = charts.line_color(report(), "region", list(sizes(30)), hues)
    for hue in (*over.values(), line):
        assert not theme._grey(hue)


def unit(spec):
    while "layer" in spec:
        spec = spec["layer"][0]
    return spec


@pytest.mark.parametrize("kind", SPLIT)
def test_vega_names_eight_and_draws_every_figure(kind):
    df = rows(sizes(30))
    chart = charts.drawable(charts.build(df, kind, report(), "day", [AMOUNT], "region", Grain.MONTH))
    spec = chart.to_dict()
    color = unit(spec)["encoding"]["color"]
    assert color["legend"]["values"] == [f"R{i}" for i in range(22, 30)] and color["legend"]["title"] == ["8 of 30 named, the others in grey"]
    assert color["scale"]["domain"] == list(sizes(30)) and color["scale"]["range"][:22] == [theme.others()] * 22
    assert len(set(color["scale"]["range"][22:])) == 8
    drawn = pd.DataFrame(next(iter(spec["datasets"].values())))
    assert sorted(drawn[AMOUNT.alias]) == sorted(df[AMOUNT.alias]) and sorted(drawn["region"]) == sorted(df["region"])
    if kind is ChartType.LINE:  # the named ones are drawn last
        assert not drawn["region"].isin(color["legend"]["values"])[:22 * 3].any()


@pytest.mark.parametrize("kind", SPLIT)
def test_plotly_names_the_same_eight_in_the_same_colours(kind):
    df = rows(sizes(30))
    figure = charts_plotly.build(df, kind, report(), "day", [AMOUNT], "region", Grain.MONTH)
    named = largest(df, kind=kind)
    assert len(figure.data) == 30 and figure.layout.legend.title.text == "8 of 30 named, the others in grey"
    for trace in figure.data:
        color = trace.marker.color if trace.type == "bar" else trace.line.color
        assert (trace.showlegend, color) == (trace.name in named, named.get(trace.name, theme.others()))
    if kind is ChartType.LINE:
        assert {t.name for t in figure.data[-8:]} == set(named)


def test_measures_over_a_split_one_keep_their_legend():
    df = rows(sizes(30))
    figure = charts_plotly.build(df, ChartType.COLUMN_STACKED, report(), "day", [AMOUNT, COUNT], "region", Grain.MONTH)
    assert sum(bool(t.showlegend) for t in figure.data) == 9
    spec = charts.drawable(charts.build(df, ChartType.COLUMN_STACKED, report(), "day", [AMOUNT, COUNT], "region", Grain.MONTH)).to_dict()
    assert len(unit(spec)["encoding"]["color"]["legend"]["values"]) == 8 and "'stroke'" in str(spec)


def test_a_chart_of_bars_leaves_room_for_eight_names_not_a_hundred():
    def height(n):
        return charts.bars_height(rows(sizes(n)), ChartType.BAR_STACKED, report(), "day", [AMOUNT], "region")

    assert height(100) == height(9) < height(8) + 2 * charts.LEGEND_ROW_PX + 1


def test_the_session_remembers_each_chart_apart(monkeypatch):
    import streamlit as st

    monkeypatch.setattr(st, "session_state", {})

    def named(where, df):
        return chart_engine.named(where, df, ChartType.LINE, report(), "day", [AMOUNT], "region", Grain.MONTH, None)

    first = named("a", rows(sizes(12)))
    other = rows({k: 100 - v for k, v in sizes(12).items()})
    assert named("a", other) == first == named("a", other)
    assert set(named("b", other)) == {f"R{i:02}" for i in range(8)}


def test_a_colour_taken_back_is_gone(monkeypatch):
    """*Reset colours* left it: it had been remembered as that of a value named before."""
    import streamlit as st

    monkeypatch.setattr(st, "session_state", {})

    def named(colors=None, measure=AMOUNT, df=None):
        return chart_engine.named("a", rows(sizes(12)) if df is None else df, ChartType.LINE, report(), "day", [measure], "region", Grain.MONTH, None, colors)

    first = named()
    assert named({"R00": "#123456"})["R00"] == "#123456"  # a small one: it takes the place of the smallest named
    assert named() == first
    assert named({"R08": "#123456"})["R08"] == "#123456"
    assert set(named()) == set(first) and named()["R08"] in theme.series()


def test_another_measure_names_its_own_largest(monkeypatch):
    import streamlit as st

    monkeypatch.setattr(st, "session_state", {})
    df = rows(sizes(12))
    df[COUNT.alias] = 100 - df[AMOUNT.alias]
    for measure, wanted in ((AMOUNT, range(4, 12)), (COUNT, range(8)), (AMOUNT, range(4, 12))):
        assert set(chart_engine.named("a", df, ChartType.LINE, report(), "day", [measure], "region", Grain.MONTH, None)) == {f"R{i:02}" for i in wanted}


def test_the_lines_named_are_drawn_last_over_a_text_axis_too():
    df = rows(sizes(30)).assign(day=lambda d: d["day"].dt.strftime("%b"))
    asked = parse_report((REPORT % "").replace("type: date, groupable: true, grains: all", "groupable: true"))
    spec = charts.drawable(charts.build(df, ChartType.LINE, asked, "day", [AMOUNT], "region")).to_dict()
    drawn = pd.DataFrame(next(iter(spec["datasets"].values())))
    assert sorted(set(drawn["region"][-8 * 3:])) == [f"R{i}" for i in range(22, 30)]
    assert unit(spec)["encoding"]["x"].get("sort") is None  # so the axis is in its values' order, whatever the rows'


def test_a_measure_called_like_a_value_keeps_its_entry():
    df = rows(sizes(30)).replace({"region": {"R00": "Count of Amount"}})
    assert charts.series_names(report(), [COUNT])[COUNT.alias] == "Count of Amount"
    figure = charts_plotly.build(df, ChartType.COLUMN_STACKED, report(), "day", [AMOUNT, COUNT], "region", Grain.MONTH)
    assert [t.showlegend for t in figure.data if t.name == "Count of Amount"] == [False, True]


def test_a_legend_in_a_cell_says_it_on_two_lines():
    text = charts.few_title(8, 100)
    assert charts.title_lines(text, charts.LEGEND_WIDTH) == [text]
    assert charts.title_lines(text, 480) == [text]
    lines = charts.title_lines(text, 240)
    assert len(lines) == 2 and " ".join(lines) == text and max(map(len, lines)) <= 24


def test_the_html_page_names_those_on_screen(monkeypatch):
    from yamlboard import html_report
    from yamlboard.query import Group
    from yamlboard.schema import ChartFormat

    monkeypatch.setattr(theme, "current", lambda *_: theme.Theme(light=theme.Side(), dark=theme.Side()))
    monkeypatch.setattr(theme, "_reader_mode", lambda: None)  # a file is built with no reader

    def legend(named):
        spec = html_report.specification(rows(sizes(12)), ChartType.LINE, report(), Group("day", Grain.MONTH), [AMOUNT], Group("region"), None,
                                         ChartFormat(), None, named)
        color = unit(spec)["encoding"]["color"]
        return {v: color["scale"]["range"][color["scale"]["domain"].index(v)] for v in color["legend"]["values"]}

    assert set(legend(None)) == {f"R{i:02}" for i in range(4, 12)}
    on_screen = {f"R{i:02}": hue for i, hue in enumerate(theme.few(theme.DARK)[:8])}  # read on the dark side; the file is light
    assert legend(on_screen) == dict(zip(on_screen, theme.few(theme.LIGHT)[:8], strict=True))


@pytest.mark.parametrize("page", ["#FFFFFF", "#0E1117", "#777777", "#8C8C8C", "#C0C0C0", "#FFF4D6", "#123456"])
def test_the_grey_reads_on_any_page(monkeypatch, page):
    monkeypatch.setattr(theme.Theme, "page", lambda self, mode: {"background": page})
    assert theme.contrast(theme.others(), page) >= 3
    assert page not in ("#FFFFFF", "#0E1117") or theme.others() == theme.OTHERS
